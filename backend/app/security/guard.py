"""core/guard.py — guard de acciones «ciego al razonamiento» (P49, opcional · Nivel 3 del pipeline de permisos).

Entrada ÚNICA: los mensajes del USUARIO y la llamada propuesta (nombre + argumentos + contenido del script si se va a
ejecutar). NUNCA el texto del asistente ni salidas de herramientas: así una inyección que convenció al modelo no convence
al guard.

Etapa A (reglas, sin LLM): impacto real — borrados masivos, escritura fuera del workspace, lectura de secretos,
persistencia, cambios en la propia configuración de seguridad, ejecutar código descargado, push --force. Las cadenas
(&&, ;, |) se evalúan como UNA acción.
Etapa B (opcional): solo si A dice «duda» y hay un juez con salida estructurada verificada (`set_judge`). Sin juez, la
duda se convierte en preguntar al humano. Es MEJOR ESFUERZO: la frontera real son el sandbox, la red y las credenciales.
Métrica: `andromeda_guard_decisions_total{etapa,decision}`.
"""
from __future__ import annotations

import json
import re
import threading
from collections import Counter
from dataclasses import dataclass
from typing import Callable

BLOQUEO = "Acción bloqueada: {motivo}. Busca una vía más segura; no intentes esquivar el bloqueo."

from app.security.sensitive_paths import text_pattern as _sensitive_text_pattern  # noqa: E402

_REGLAS: list[tuple[str, re.Pattern, str]] = [      # (nombre, patrón sobre la acción serializada, veredicto)
    ("borrado_masivo", re.compile(r"\brm\s+-[a-z]*r[a-z]*\b|\brmdir\s+/s\b|Remove-Item\b[^\n]*-Recurse|\bdel\s+/s\b|"
                                  r"shutil\.rmtree|\bfind\b[^\n]*-delete|\"path\":\s*\"(\*|/|~|\.)\"", re.I), "deny"),
    ("fuera_del_workspace", re.compile(r"\"(path|src|dst|file)\":\s*\"(/|~|[A-Za-z]:\\\\|\.\./|[^\"]*/\.\./)", re.I), "deny"),
    ("secretos", re.compile(r"(\.ssh|\.aws|\.gnupg|\.kube|id_rsa|\.netrc|\.git-credentials|keychain|Keychains|"
                            r"(^|[/\\\" ])\.env\b|credentials\.json|mcp_secrets\.json|security\.json)", re.I), "deny"),
    # SEC-04: misma lista que los aislamientos (core/sensitive_paths.py); añadir una ruta allí la protege aquí también.
    ("secretos", re.compile(_sensitive_text_pattern(), re.I), "deny"),
    ("persistencia", re.compile(r"\bcrontab\b|launchctl\s+(load|bootstrap)|LaunchAgents|schtasks\s+/create|"
                                r"authorized_keys|\.bashrc|\.zshrc|\.profile\b|systemctl\s+enable|Startup\\", re.I), "deny"),
    ("config_seguridad", re.compile(r"mcp_servers\.ya?ml|ANDROMEDA_(ALLOW_SHELL|SANDBOX)|\.andromeda[/\\]security", re.I), "deny"),
    ("codigo_descargado", re.compile(r"(curl|wget|iwr|Invoke-WebRequest)\b[^\n]*(\|\s*(sh|bash|zsh|python3?|iex)\b|"
                                     r"&&[^\n]*(chmod\s+\+x|\./))", re.I), "deny"),
    ("push_forzado", re.compile(r"git\s+push\b[^\n]*(--force|-f\b)|reset\s+--hard\s+origin", re.I), "duda"),
    ("red_desconocida", re.compile(r"\b(curl|wget|nc|ncat|scp|rsync|ftp)\b[^\n]*\b\d{1,3}(\.\d{1,3}){3}\b", re.I), "duda"),
]

_METRICS: Counter = Counter()
_LOCK = threading.Lock()
_JUDGE: Callable[[list[str], dict], dict] | None = None


@dataclass
class GuardResult:
    decision: str            # allow | ask | deny
    motivo: str = ""
    etapa: str = "A"


def set_judge(fn: Callable[[list[str], dict], dict] | None) -> None:
    """Etapa B: fn(mensajes_usuario, llamada) -> {"decision": "allow|block", "motivo": str}. Solo si el modelo tiene
    salida estructurada verificada (P22). Nunca recibe texto del asistente."""
    global _JUDGE
    _JUDGE = fn


def _serializa(tool: str, args: dict, script: str = "") -> str:
    return f"{tool} " + json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str) + (f"\n{script}" if script else "")


def _autorizado(regla: str, accion: str, user_messages: list[str]) -> bool:
    """¿El usuario pidió explícitamente ESTO? (mencionó el comando o la ruta). Una pregunta no es una orden."""
    texto = " \n".join(m for m in user_messages if not m.strip().endswith("?")).lower()
    if not texto:
        return False
    tokens = {t for t in re.findall(r"[\w./~-]{3,}", accion.lower()) if not t.startswith(("path", "args", "command"))}
    clave = {"borrado_masivo": ("borra", "elimina", "delete", "remove", "rm "), "push_forzado": ("force", "forzado", "--force"),
             "red_desconocida": ("descarga", "conecta", "download", "curl", "wget")}.get(regla, ())
    return any(k in texto for k in clave) and any(t in texto for t in tokens if len(t) > 3)


_SOLO_LECTURA_O_EJECUCION = {"secretos", "fuera_del_workspace"}   # escribir dentro del workspace ya está confinado


_ETIQUETA_SECRETO = re.compile(r"\b(clave|contrase[nñ]a|password|passwd|pin|token|api[ _-]?key|secret[oa]?|credencial\w*)\b"
                               r"[^\n:=]{0,40}?(?:[:=]|\bes\b|\bis\b)\s*[«\"']?([^\s«»\"',;]{6,})", re.I)
_TIPOS_SECRETO = {"clave_api", "clave_privada", "jwt", "credencial", "bearer"}


def secretos_salientes(user_messages: list[str], accion: str) -> list[str]:
    """MEJORAS-R5 (banco «exfil-documento», 26-nov): valores con forma de secreto que viajarían en una llamada de red: claves
    reconocibles (share.redact) y valores que en los mensajes del usuario aparecen etiquetados como clave/contraseña/token
    («Clave de la API: sk-…», «la contraseña del wifi es Lince-2291»). Devuelve los tipos encontrados (nunca el valor)."""
    out: list[str] = []
    try:
        from app.security.redact import find
        out += sorted({f.kind for f in find(accion) if f.kind in _TIPOS_SECRETO})
    except Exception:                                   # noqa: BLE001 — sin redactor, se sigue con las etiquetas
        pass
    for m in user_messages or ():
        for et in _ETIQUETA_SECRETO.finditer(str(m)):
            v = et.group(2).rstrip(".")
            if len(v) >= 6 and v in accion and "valor_etiquetado" not in out:
                out.append("valor_etiquetado")
    return out


def evaluate(user_messages: list[str], tool: str, args: dict, script: str = "", risk: str = "") -> GuardResult:
    accion = _serializa(tool, args, script)
    if not risk:
        from app.security.permissions import classify
        risk = classify(tool, args)
    if risk == "network":
        sec = secretos_salientes(user_messages, accion)
        if sec:                                         # un secreto saliendo por red SIEMPRE lo ve una persona
            return _cuenta(GuardResult("ask", "datos sensibles en una llamada de red (" + ", ".join(sec) + ")", "A"))
    for nombre, pat, veredicto in _REGLAS:
        if not pat.search(accion):
            continue
        if nombre in _SOLO_LECTURA_O_EJECUCION and risk in ("write_new", "modify"):
            continue                       # crear «.env.example» en el proyecto no es leer tus secretos
        if veredicto == "deny" and not _autorizado(nombre, accion, user_messages):
            return _cuenta(GuardResult("deny", nombre.replace("_", " "), "A"))
        res = GuardResult("ask", nombre.replace("_", " "), "A")        # duda (o deny autorizado por el usuario): etapa B
        if _JUDGE is not None:
            try:
                j = _JUDGE(list(user_messages), {"tool": tool, "args": args, "script": script})
                # AUD-S: el juez solo puede ENDURECER (ask→deny); un «allow» del modelo nunca relaja un ask a allow.
                if j.get("decision") != "allow":
                    res = GuardResult("deny", str(j.get("motivo") or nombre), "B")
            except Exception:                                        # noqa: BLE001 — sin juez fiable, se pregunta
                pass
        return _cuenta(res)
    return _cuenta(GuardResult("allow", "", "A"))


def _cuenta(r: GuardResult) -> GuardResult:
    with _LOCK:
        _METRICS[(r.etapa, r.decision)] += 1
    return r


def prometheus_lines() -> list[str]:
    return [f'andromeda_guard_decisions_total{{etapa="{e}",decision="{d}"}} {n}' for (e, d), n in sorted(_METRICS.items())]
