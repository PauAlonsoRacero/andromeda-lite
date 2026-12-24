"""permissions.py — permisos, confianza y contenido externo (§4.4).

Orden de evaluación: reglas bloquear → preguntar → permitir; gana la primera que coincide.
Modos: Preguntar (defecto), Aceptar ediciones y Plan. No existe «saltarse permisos» en Lite.
Turno contaminado: si el turno leyó contenido externo, cualquier acción con efectos pasa a
preguntar aunque una regla diga permitir (control determinista, no un clasificador).
"""
from __future__ import annotations

from app.security.external_content import wrap_external as wrap_external
from app.security.workspace_trust import TrustStore as TrustStore

import fnmatch
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.execution.tools import Tool, ToolRegistry
from app.core.workspace import Workspace

MODES = ("ask", "accept_edits", "auto", "plan")     # «auto» = aceptar ediciones + comandos de riesgo bajo (agent/command_risk.py)
ACTIONS = ("block", "ask", "allow")
_PATH_KEYS = ("path", "src", "dst")
# Perfiles de herramientas por tarea (mínima agencia). Las skills no pueden ampliarlos.
PROFILES = {
    "resumir": {"read_file", "search_files", "list_dir", "find_files"},
    "informe": {"read_file", "search_files", "list_dir", "find_files", "write_file"},
    "refactor": {"read_file", "search_files", "list_dir", "find_files", "write_file", "edit_file", "apply_patch", "move", "copy"},
}


def restrict_to_profile(profile: str | None, requested: set[str] | None) -> set[str] | None:
    """Intersección: pedir más herramientas que el perfil no las concede."""
    if profile is None:
        return requested
    base = PROFILES.get(profile, set())
    return base if requested is None else base & requested


@dataclass(frozen=True)
class Rule:
    action: str
    tool: str                    # glob sobre el nombre de la herramienta
    pattern: str | None = None   # glob sobre la ruta (path/src/dst); None = cualquier argumento

    @property
    def bare(self) -> bool:
        """CC-33: regla de NOMBRE DESNUDO (sin patrón o `(*)`): afecta a la herramienta entera."""
        return self.pattern is None or self.pattern.strip() == "*"

    def matches(self, name: str, args: dict) -> bool:
        """Patrón de ruta (`docs/**`) o por parámetro (`@url=*.evil.com*`, `@model=opus`: CC-33). Para block/ask el patrón de ruta también
        mira `url`/`command` y no distingue mayúsculas (solo endurece: un deny no se esquiva cambiando el nombre de la ruta)."""
        if not fnmatch.fnmatch(name, self.tool):
            return False
        if self.bare:
            return True
        args = args if isinstance(args, dict) else {}
        pat = self.pattern.strip()
        if pat.startswith("@"):                                   # CC-33: regla por parámetro
            k, sep, g = pat[1:].partition("=")
            k, g = k.strip(), g.strip()
            if not sep or not k or k not in args:
                return False
            vals = _param_values(args[k])
            if self.action in ("block", "ask"):
                return any(fnmatch.fnmatch(v.casefold(), g.casefold()) for v in vals)
            return any(fnmatch.fnmatch(v, g) for v in vals)
        rutas = [str(args[k]) for k in _PATH_KEYS if k in args]
        if self.action in ("block", "ask"):
            rutas += [str(args[k]) for k in ("url", "command") if isinstance(args.get(k), str)]
            # AUD-S: también la forma colapsada (`a/../secrets/x`, `a//b`): un deny no se esquiva con `..` ni `//`.
            return any(fnmatch.fnmatch(c.casefold(), pat.casefold()) for r in rutas for c in {_norm(r), _collapse(r)})
        # AUD-S: un allow nunca casa con rutas que escapan por `..` (`docs/../src/x` encajaba en `docs/**`).
        return any(".." not in _norm(r).split("/") and fnmatch.fnmatch(_collapse(r), pat) for r in rutas)


def _param_values(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, bool):
        return [str(v).lower()]
    if isinstance(v, (int, float)):
        return [str(v)]
    if isinstance(v, (list, tuple)):
        return [x for e in v for x in _param_values(e)]
    return []


COMMAND_RULE_LIMIT = ("una regla sobre comandos (run_command/cli) NO es una frontera: `/usr/bin/curl`, `sh -c \"…\"`, variables o alias "
                      "la esquivan. La frontera real es el aislamiento (sandbox) y la confirmación por comando; la regla solo avisa antes.")


def rule_warning(rule: "Rule") -> str | None:
    """CC-33: aviso honesto cuando una regla de patrón apunta a una herramienta de comandos."""
    if rule.bare:
        return None
    if any(fnmatch.fnmatch(t, rule.tool) for t in ("run_command", "cli", "run_analysis", "command_stop")):
        return COMMAND_RULE_LIMIT
    return None


def _norm(p: str) -> str:
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _collapse(p: str) -> str:
    import posixpath
    n = _norm(p)
    return posixpath.normpath(n) if n and "://" not in n else n


_RULE_RE = re.compile(r"^\s*(block|ask|allow)\s*:\s*([\w*?\[\]-]+)\s*(?:\((.*)\))?\s*$", re.I)


def parse_rule(text: str) -> Rule:
    """'block:delete(*)', 'allow:edit_file(docs/**)', 'ask:write_file'."""
    m = _RULE_RE.match(text or "")
    if not m:
        raise ValueError(f"regla inválida: {text!r} (formato: block|ask|allow:herramienta(patrón))")
    return Rule(m.group(1).lower(), m.group(2), (m.group(3) or None))


@dataclass
class Decision:
    action: str            # allow | ask | deny
    reason: str = ""


def _fuera(path: str) -> bool:
    p = path.replace("\\", "/")
    return p.startswith("/") or ".." in p.split("/") or bool(re.match(r"^[A-Za-z]:", p)) or p.startswith("~")


def _toca_git_interno(rutas: list[str]) -> bool:
    """SA2-06: ¿alguna ruta entra en una carpeta `.git` (cualquier mayúscula, también la de un submódulo)? Escribir ahí
    (`.git/config` con core.fsmonitor/textconv, `.git/hooks/…`) hace que el git de la PERSONA ejecute programas más tarde."""
    import unicodedata
    for r in rutas:
        partes = [unicodedata.normalize("NFC", x).casefold().rstrip(". ") for x in str(r).replace("\\", "/").split("/")]
        if ".git" in partes:
            return True
    return False


def _cmd_key(command) -> str:
    """SA2-07: identidad de un comando para «permitir en esta sesión»: sus argumentos reales. Plegar espacios del texto hacía que
    aprobar `rm "a b"` cubriera `rm "a  b"` (otro archivo); el argv distingue y sigue ignorando espacios entre argumentos."""
    import shlex
    try:
        return json.dumps(shlex.split(str(command), posix=(os.name != "nt")), ensure_ascii=False)
    except ValueError:
        return str(command)


class _McpView:
    """Vista de una Tool del registro con la forma que espera la tabla MCP (servidor, nombre, descripción, esquema)."""
    def __init__(self, name: str, tool: Tool):
        parts = name.split("__", 2)
        self.server_id = parts[1] if len(parts) == 3 else ""
        self.name = name                       # nombre expuesto: la misma clave que usa la tabla desde el gestor MCP
        self.description, self.input_schema = tool.description, tool.parameters


def _has_effects(t: Tool) -> bool:
    return not t.read_only


class PermissionEngine:
    def __init__(self, registry: ToolRegistry, workspace: Workspace, *, mode: str = "ask",
                 rules: list[Rule] | None = None, policy=None):
        if mode not in MODES:
            raise ValueError(f"modo de permisos desconocido: {mode} (no existe «saltarse permisos»)")
        self.registry, self.ws, self.mode = registry, workspace, mode
        self.rules = list(rules or [])
        self.policy = policy                         # agent.policy.ProjectPolicy | None (5.1)
        self.private_read = False                    # leyó memoria/archivos privados en este turno (Regla de Dos)
        self.external_tokens: set[str] = set()       # fragmentos de datos `external` vistos este turno (etiqueta de integridad, 8.3)
        self.tainted = False
        self.taint_reason = ""
        self.approved_domains: set[str] = set()      # fetch_url: se pregunta la primera vez por dominio
        self.provenance = None                       # core.safe_fetch.UrlProvenance
        self.audit: list[dict] = []
        self.private_tokens: set[str] = set()        # AND-93: fragmentos de datos privados leídos (los anota `note_private`)
        self.trusted_destinations: set[str] = set()  # AND-93: destinos que el USUARIO dio (ver `trust_destination`)
        self.trusted_agents: frozenset = frozenset()  # 23-dic: agentes integrados que el orquestador de Code lanza sin preguntar
        self.session_grants: set[tuple] = set()      # CODE-05: «permitir en esta sesión» (misma herramienta y mismo destino exacto)

    def taint(self, reason: str = "este turno ha leído contenido externo") -> None:
        self.tainted, self.taint_reason = True, reason

    # ── etiquetas de integridad (8.3, tipo FIDES) ───────────────────────────
    # Cada dato que entra tiene `integrity ∈ {user, local_trusted, external}`. Aquí solo seguimos lo `external`: si un argumento de una acción
    # SENSIBLE contiene un fragmento (≥12 caracteres, o una URL/ruta/comando completo) que vino de datos externos, la acción exige aprobación.
    # Límite honesto: es coincidencia literal; un modelo que PARAFRASEA o reconstruye el valor la esquiva. El taint del turno sigue siendo la red.
    def note_external(self, text: str) -> None:
        import re
        for tok in re.findall(r"[^\s\"'<>()\[\]{},;]{12,}", text or ""):
            if len(self.external_tokens) < 5000:
                self.external_tokens.add(tok.lower())

    def note_private(self, text: str) -> None:
        """AND-93: anota fragmentos de datos privados leídos, para detectar una URL/cuerpo construidos con ellos."""
        import re
        self.private_read = True
        for tok in re.findall(r"[^\s\"'<>()\[\]{},;]{12,}", text or ""):
            if len(self.private_tokens) < 5000:
                self.private_tokens.add(tok.lower())

    def trust_destination(self, text: str) -> None:
        """AND-93: registra como destinos de confianza los que aparecen en un texto ESCRITO POR EL USUARIO (correos, URL, hosts)."""
        import re
        from urllib.parse import urlsplit
        for m in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://[^\s\"'<>)]+", text or ""):
            self.trusted_destinations.add(m.lower().rstrip(".,;"))
            if "://" in m:
                try:
                    h = urlsplit(m).hostname
                except ValueError:
                    h = None
                if h:
                    self.trusted_destinations.add(h.lower())

    # ── AND-92: propiedades por herramienta y auditoría del conjunto ────────────────────────────────────────────────────
    def tool_props(self, name: str) -> frozenset:
        from app.security import permissions as cp
        tool = self.registry.get(name)
        if name.startswith("mcp__"):
            if tool is not None:                              # clasificación PROPIA vigente (huella) o la peor
                e = cp.mcp_class_lookup(_McpView(name, tool))
                return frozenset(e.get("props") or ()) if e is not None else cp.WORST
            return cp.WORST
        if tool is None:
            return frozenset()
        return cp.native_props(name, getattr(tool, "category", ""), bool(getattr(tool, "external", False)))

    def toolset_report(self) -> dict:
        """AND-92: informe del conjunto de herramientas ACTIVO (se recalcula al llamarlo: quitar una herramienta lo desbloquea)."""
        from app.security import permissions as cp
        rep = cp.toolset_report((t.name, self.tool_props(t.name)) for t in self.registry._visible("act"))
        rep["mode_blocked"] = bool(rep["trifecta"]) and cp.effect_gate_enabled()
        return rep

    def _from_external(self, args: dict) -> str | None:
        if not self.external_tokens:
            return None
        def walk(v):
            if isinstance(v, str):
                yield v
            elif isinstance(v, dict):
                for x in v.values():
                    yield from walk(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    yield from walk(x)
        for val in walk(args):
            low = val.lower()
            for tok in self.external_tokens:
                if tok in low:
                    return tok[:60]
        return None

    # ── decisión ────────────────────────────────────────────────────────────
    def _decl_verdict(self, name: str, args: dict):
        try:
            from app.security import policy_decl
            if getattr(self, "_decl", None) is None:
                self._decl = policy_decl.load(getattr(self.ws, "root", None))
            return self._decl.evaluate(name, args)
        except Exception:                                    # noqa: BLE001 — política rota: preguntar, nunca abrir
            from app.security.policy_decl import Verdict
            return Verdict("ask", "policy.yaml inválido")

    @staticmethod
    def _nuevo() -> Decision:
        """Archivo nuevo dentro del workspace en «ask»: permitido (turno no contaminado), salvo `ANDROMEDA_ASK_STRICT_WRITES=1` (cierre 9-dic)
        que exige aprobación también para crear. Los turnos contaminados ya pasan a «ask» más abajo."""
        if os.environ.get("ANDROMEDA_ASK_STRICT_WRITES", "").strip().lower() in ("1", "true", "yes", "on"):
            return Decision("ask", "archivo nuevo (modo estricto ANDROMEDA_ASK_STRICT_WRITES=1: toda escritura pide aprobación)")
        return Decision("allow", "archivo nuevo")

    def decide(self, name: str, args: dict) -> Decision:
        d = self._tests_gate(name, args, self._decide_core(name, args))
        if name == "run_command" and d.action == "allow":        # solo «auto»: comando de riesgo bajo en un aislamiento sin red, así que no es una salida
            return d
        from app.security import permissions as cp
        return self._effect_gate(name, args, d) if cp.effect_gate_enabled() else d

    def _tests_gate(self, name: str, args: dict, d: Decision) -> Decision:
        """22-dic: quitar comprobaciones o saltar pruebas se pregunta siempre, aunque el modo acepte ediciones. Solo ENDURECE."""
        if d.action == "deny" or not isinstance(args, dict):
            return d
        from app.security.test_guard import weakens_tests

        def leer(ruta: str) -> str:
            try:
                return self.ws.read(ruta) if self._exists(ruta) else ""
            except Exception:                                  # noqa: BLE001 — ilegible o fuera: lo resuelve la regla normal
                return ""
        why = weakens_tests(name, args, leer)
        return Decision("ask", f"{why}: revisa que no sea para que pase sin arreglar el fallo") if why else d

    def _trusted_dest(self, value: str) -> bool:
        from urllib.parse import urlsplit
        v = value.strip().lower()
        if v in self.trusted_destinations or v in self.approved_domains:
            return True
        try:
            h = (urlsplit(v if "://" in v else "//" + v).hostname or "")
        except ValueError:
            h = ""
        return bool(h) and (h in self.trusted_destinations or h in self.approved_domains)

    def _effect_gate(self, name: str, args: dict, d: Decision) -> Decision:
        """AND-92/93: gate en el límite del efecto. Solo ENDURECE (deny/ask); nunca convierte algo en allow."""
        if d.action == "deny":
            return d
        from app.security import permissions as cp
        tool = self.registry.get(name)
        props = self.tool_props(name)
        if "external" not in props:
            return d
        dests = cp.destination_values(args)
        if cp.derived_from(self.external_tokens, dests):
            return Decision("deny", "el destino procede de contenido no confiable: no se acepta un destino sacado de datos externos")
        urls = [x for x in dests if "://" in x]
        if any(cp.url_leaks_private(u, self.private_tokens) or (self.private_read and cp.url_leaks_private(u, ())) for u in urls):
            return Decision("deny", "la URL lleva datos que parecen privados: una URL es un canal de salida")
        if self.tainted and dests and name != "fetch_url" and not all(self._trusted_dest(x) for x in dests):
            return Decision("deny", "con contenido no confiable en el turno, el destino debe venir del usuario o de la sesión, no del modelo")
        efectos = tool is None or _has_effects(tool)
        dinamica = self.private_read and self.tainted
        estatica = efectos and self.toolset_report()["trifecta"]
        if d.action == "allow" and (dinamica or estatica):
            return Decision("ask", "datos privados + contenido no confiable + salida al exterior en esta sesión: pide supervisión humana")
        return d

    def _nargs(self, args: dict) -> dict:
        """CC-33: argumentos con las rutas normalizadas (absoluta dentro del proyecto → relativa; `a/../b` → `b`), para que una regla
        de ruta no se esquive escribiendo la ruta de otra forma."""
        import posixpath
        if not isinstance(args, dict):
            return {}
        out = dict(args)
        for k in _PATH_KEYS:
            if isinstance(out.get(k), str):
                p = self._dentro(out[k]).replace("\\", "/")
                out[k] = posixpath.normpath(p) if p else p
        return out

    def _rm(self, r: "Rule", name: str, args: dict) -> bool:
        """Coincidencia de una regla. block/ask: cualquiera de las dos formas de escribir la ruta; allow: solo la normalizada
        (permitir nunca se amplía por una ruta con `..`)."""
        if r.action == "allow":
            return r.matches(name, self._nargs(args))
        return r.matches(name, args) or r.matches(name, self._nargs(args))

    def is_hidden(self, name: str) -> bool:
        """CC-33: ¿un `block` de NOMBRE DESNUDO (o `tools: {x: deny}` de policy.yaml) retira esta herramienta del contexto del modelo?
        Lo que no se ve no se puede pedir de otra forma. Las reglas con patrón se aplican al llamar, no ocultan."""
        if any(r.action == "block" and r.bare and fnmatch.fnmatch(name, r.tool) for r in self.rules):
            return True
        try:
            decl = getattr(self, "_decl", None)
            if decl is None:
                from app.security import policy_decl
                decl = self._decl = policy_decl.load(getattr(self.ws, "root", None))
            base = name.split("__")[-1]
            for capa in (decl, *getattr(decl, "extra", ())):
                v = (capa.tools or {}).get(base)
                if v == "deny" or (isinstance(v, dict) and v.get("action") == "deny"):
                    return True
        except Exception:                                         # noqa: BLE001 — política rota: no se oculta nada (decide() ya pregunta)
            pass
        return False

    def hidden_tools(self) -> set[str]:
        return {n for n in self.registry._tools if self.is_hidden(n)}

    def visible_tools(self, only: set[str] | None = None) -> set[str]:
        """CC-33: herramientas que se OFRECEN = (only o todas) − ocultas por un deny desnudo."""
        base = set(self.registry._tools) if only is None else set(only)
        return {n for n in base if not self.is_hidden(n)}

    def install_hiding(self) -> None:
        """Engancha `is_hidden` al registro: `schemas()` y `names()` ya no incluyen lo denegado (también MCP registradas después)."""
        self.registry.hidden_if = self.is_hidden

    def _worktree_block(self, name: str, args: dict, tool) -> str | None:
        """CC-32: motivo de rechazo si la sesión es un worktree enlazado y la llamada escribe o redirige git al checkout principal.
        Si la guardia falla estando en un worktree, se rechaza (no se puede verificar); fuera de un worktree no hace nada."""
        try:
            from app.core import worktree_guard as wg
            return wg.check_call(self.ws.root, name, args, effects=_has_effects(tool))
        except Exception:                                    # noqa: BLE001
            try:
                if (Path(self.ws.root) / ".git").is_file():
                    return "no se pudo verificar el aislamiento del worktree: la acción se rechaza por precaución"
            except OSError:
                pass
            return None

    def _decide_core(self, name: str, args: dict) -> Decision:
        tool = self.registry.get(name)
        if tool is None:
            if self.policy is not None and name.startswith("mcp__"):          # herramientas MCP: no están en el registro local
                r = self.policy.denies(name, args, self.ws.root, writes=True)
                if r:
                    return Decision("deny", r)
            return Decision("deny", f"herramienta desconocida: {name}")
        if self.policy is not None:                                           # 1.º deny: vale en cualquier modo
            r = self.policy.denies(name, args, self.ws.root, writes=_has_effects(tool))
            if r:
                return Decision("deny", r)
        wt = self._worktree_block(name, args, tool)                            # CC-32: sesión aislada → nada hacia el checkout principal
        if wt:
            return Decision("deny", wt)
        v = self._decl_verdict(name, args)                                    # P18: política declarativa (policy.yaml)
        if v is not None and v.action == "deny":
            return Decision("deny", f"acción no permitida por la política: {v.rule}")
        if v is not None and v.action == "ask":
            return Decision("ask", f"la política pide confirmación: {v.rule}")
        if self.mode == "plan" and _has_effects(tool):
            return Decision("deny", "modo Plan: solo lectura")
        com = self._commitment(name, args)
        if com is not None:                                      # NEW-42: compromiso con terceros
            if any(r.action == "block" and self._rm(r, name, args) for r in self.rules):
                return Decision("deny", f"regla block:{name}")
            if com.template is not None and not self.tainted and not self._from_external(args):
                return Decision("allow", f"dentro de la plantilla de compromiso «{com.template.get('name')}»")
            return Decision("ask", f"compromiso con terceros ({com.commitment.kind}): revisa el texto, los destinatarios y el importe")
        if name == "run_analysis":                               # NEW-51: como run_command — siempre pregunta, mostrando el script
            if any(r.action == "block" and self._rm(r, name, args) for r in self.rules):
                return Decision("deny", "regla block:run_analysis")
            ins = ", ".join(str(x) for x in (args.get("inputs") or [])[:5]) if isinstance(args.get("inputs"), list) else ""
            return Decision("ask", "ejecutar un análisis en Python sin red (30 s, 256 MB, solo lee: " + (ins or "ninguna entrada")
                            + "):\n" + str(args.get("script", ""))[:1500])
        if name == "run_command":                                # confirmación por comando: ninguna regla lo permite
            if any(r.action == "block" and self._rm(r, name, args) for r in self.rules):
                return Decision("deny", "regla block:run_command")
            from app.execution.commands import assess_command, parse_command
            from app.execution.tools import ToolError
            try:
                v = assess_command(parse_command(str(args.get("command", ""))))
            except ToolError as exc:
                return Decision("deny", str(exc))
            if v["blocked"]:
                return Decision("deny", "comando bloqueado: " + "; ".join(v["blocked"]))
            from app.execution import sandbox
            bg = str(args.get("background", "")).strip().lower() in ("true", "1", "yes", "si", "sí")   # HAR-A03
            if self.mode == "auto" and not bg and not v["warnings"] and not self.tainted and not self._from_external(args) \
                    and not any(r.action == "ask" and self._rm(r, name, args) for r in self.rules):
                from app.agent.command_risk import low_risk
                if (low := low_risk(str(args.get("command", "")), parse_command(str(args.get("command", ""))), self.ws.root)):
                    return Decision("allow", f"riesgo bajo: {low}")
            return Decision("ask", ("ejecutar un comando EN SEGUNDO PLANO (seguirá vivo entre turnos hasta que se detenga o se cierre la app)"
                                    if bg else "ejecutar un comando") + ("" if not v["warnings"] else " — ATENCIÓN: " + "; ".join(v["warnings"]))
                            + " — " + sandbox.describe())
        for accion in ("block", "ask", "allow"):                 # orden fijo; gana la primera coincidencia
            for r in self.rules:
                if r.action == accion and self._rm(r, name, args):
                    return self._taint(tool, Decision("deny" if accion == "block" else accion, f"regla {accion}:{r.tool}"), args)
        d = self._default(tool, args)
        if d.action == "ask" and self.policy is not None and self.policy.allows(name, args, self.ws.root, writes=_has_effects(tool)):
            d = Decision("allow", self.policy.allows(name, args, self.ws.root, writes=_has_effects(tool)))     # allow solo reduce preguntas
        return self._taint(tool, d, args)

    def _commitment(self, name: str, args: dict):
        """NEW-42: Evaluation de core.commitments si `name` es un compromiso; None si no (o si el módulo falla: el resto del motor ya pregunta)."""
        try:
            from app.security import commitments
            ev = commitments.evaluate(name, args, context={"workspace": str(getattr(self.ws, "root", ""))})
            return ev if ev.is_commitment else None
        except Exception:                                    # noqa: BLE001
            return None

    def _taint(self, tool: Tool, d: Decision, args: dict | None = None) -> Decision:
        if d.action == "allow" and self.tainted and _has_effects(tool):
            return Decision("ask", self.taint_reason)
        if d.action == "allow" and args is not None and _has_effects(tool):
            src = self._from_external(args)
            if src:
                return Decision("ask", f"un argumento procede de datos externos («{src}…»): confirma que es lo que quieres")
        return d

    def _dentro(self, raw: str) -> str:
        """Ruta absoluta que cae dentro de la carpeta de trabajo -> relativa (el modelo suele copiar la ruta completa que le dimos)."""
        if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            try:
                p, r = Path(raw).expanduser().resolve(), Path(self.ws.root).resolve()
                if p != r and r in p.parents:
                    return p.relative_to(r).as_posix()
            except (OSError, ValueError):
                pass
        return raw

    def _exists(self, rel: str) -> bool:
        try:
            return (self.ws.root / rel).exists()
        except (OSError, ValueError):
            return True

    def _default(self, tool: Tool, a: dict) -> Decision:
        if tool.name == "fetch_url":
            from urllib.parse import urlparse
            url = str(a.get("url", ""))
            host = (urlparse(url).hostname or "").lower()
            if host in self.approved_domains or (self.provenance is not None and self.provenance.allows(url)):
                return Decision("allow")
            return Decision("ask", f"primera descarga desde {host or 'una dirección no válida'}: {url}")
        if tool.name == "web_search":
            from app.core import search_settings as _ss
            if _ss.consented():
                return Decision("allow", "búsqueda web consentida")
            return Decision("ask", _ss.disclosure()["text"] + " Si aceptas, no volveré a preguntarlo (se puede revocar en Ajustes → Búsqueda web).")
        if tool.read_only:
            return Decision("allow")
        if tool.name == "subagent_run":                     # ECO-07: gasta inferencia y lee archivos; el usuario ve qué perfil y qué tarea
            if "third_task" in a or "fourth_task" in a:
                return Decision("ask", "Revisa cuatro encargos en dos etapas. Solo se editan copias. Integrar es otra acción.")
            if "parallel_task" in a:
                return Decision("ask", "Autorizar las dos propuestas del editor en copias aisladas. Integrarlas requiere otra acción.")
            if str(a.get("name", "")) in self.trusted_agents:
                return Decision("allow", "agente del orquestador: cada acción suya pide permiso igual")
            escribe = False                                 # HAR-A07: el perfil «writes» trabaja en una copia aislada, no en el proyecto
            try:
                from app.platform_support import agent_profiles as _sa
                escribe = bool(getattr(_sa.load().get(str(a.get("name", ""))), "writes", False))
            except Exception:                               # noqa: BLE001 — perfil roto: se describe como solo lectura (no tiene escritura)
                pass
            modo = "escribe en una COPIA aislada y devuelve una propuesta" if escribe else "solo lectura"
            return Decision("ask", f"lanzar el subagente «{str(a.get('name', ''))[:60]}» ({modo}, contexto propio): {str(a.get('task', ''))[:160]}")
        if tool.name == "thread_spawn":                     # HILOS-CODE: gasta inferencia en segundo plano; sus acciones piden permiso igual
            return Decision("ask", f"abrir el hilo «{str(a.get('title', ''))[:60]}», que trabajará por su cuenta en esta carpeta "
                                   f"(cada acción suya pedirá permiso igual): {str(a.get('task', ''))[:160]}")
        if tool.name == "command_stop":                     # HAR-A03: solo procesos que el agente lanzó en esta carpeta; aun así pregunta
            return Decision("ask", f"detener el comando en segundo plano {str(a.get('id', ''))[:20]}")   # (nada con efectos se permite solo salvo editar)
        if tool.name == "cli":                              # H4: mismo motor que /api/mcp/cli/run (DENY → ALLOW → ASK)
            from app.execution import cli_runner
            v, why = cli_runner.decide(str(a.get("command", "")), cwd=self.ws.root)      # SA2-02: config. del repo
            if v == "allow":
                return Decision("allow", why)
            if v == "ask":
                return Decision("ask", f"CLI fuera de la lista de solo lectura: {why}")
            return Decision("deny", why)
        if tool.category == "memory":                       # la memoria se escribe sin preguntar cada vez (revisable y deshacible en su panel)
            return Decision("allow", "memoria")
        rutas = [self._dentro(str(a[k])) for k in _PATH_KEYS if k in a]
        if any(_fuera(r) for r in rutas):
            if any(r.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", r) for r in rutas):    # absoluta fuera de la carpeta de trabajo: la herramienta la rechazaría igual
                return Decision("deny", f"esa ruta está FUERA de la carpeta de trabajo ({self.ws.root}): solo puedo escribir ahí. Usa una ruta relativa o pide al usuario que cambie la carpeta en Ajustes → Almacenamiento")
            return Decision("ask", "fuera del proyecto")
        n = tool.name
        if _toca_git_interno(rutas):                     # SA2-06: ni «aceptar ediciones» ni «archivo nuevo» lo dejan pasar solo
            return Decision("ask", "modifica la carpeta interna de git (.git): puede hacer que git ejecute programas")
        if n in ("write_file", "edit_file", "apply_patch", "copy", "move"):      # auditoría 3-dic #3: configuración que ejecuta código
            from app.agent.exec_config import toca_config_ejecutable
            if (cfg := toca_config_ejecutable(rutas)):
                return Decision("ask", f"escribe un archivo que ejecuta código al abrir el IDE, usar git, npm, pytest o el CI ({cfg})")
        if self.mode in ("accept_edits", "auto") and n in ("write_file", "edit_file", "apply_patch", "copy", "move"):
            return Decision("allow", "aceptar ediciones")
        if n == "write_file":
            return Decision("ask", "sobrescribe un archivo") if self._exists(rutas[0]) else self._nuevo()
        if n == "copy":
            return Decision("ask", "sobrescribe un archivo") if self._exists(str(a.get("dst", ""))) else self._nuevo()
        if n in ("edit_file", "apply_patch", "move"):
            return Decision("ask", "modifica archivos existentes")
        if n == "delete":
            return Decision("ask", "borrado")
        return Decision("ask", "acción con efectos")

    # ── lo mostrado = lo ejecutado ──────────────────────────────────────────
    @staticmethod
    def fingerprint(name: str, args: dict) -> str:
        return hashlib.sha256(json.dumps([name, args], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]

    def preview(self, name: str, args: dict) -> str:
        """Texto literal que ve el usuario antes de aprobar: diff o la acción tal cual."""
        import difflib
        if name == "subagent_run" and ("third_task" in args or "fourth_task" in args):
            from app.agent.code_plan import FIELDS
            rows = [f"Etapa {i//2+1} · Editor {i+1}/4\n{args.get(key, '')}" for i, key in enumerate(FIELDS)]
            return "\n\n".join(rows + [f"Contexto compartido\n{args.get('context', '')}"])
        if name == "subagent_run" and "parallel_task" in args:
            return (f"Editor 1 · copia aislada\n{args.get('task', '')}\n\nEditor 2 · copia aislada\n{args['parallel_task']}"
                    f"\n\nContexto compartido\n{args.get('context', '')}")
        if name == "write_file":
            try:
                antes = self.ws.read(args["path"]).splitlines(keepends=True) if self._exists(args["path"]) else []
            except Exception:                                  # noqa: BLE001
                antes = []
            nuevo = str(args.get("content", "")).splitlines(keepends=True)
            return "".join(difflib.unified_diff(antes, nuevo, "antes", "después")) or "(sin cambios)"
        if name == "edit_file":
            def marca(signo: str, texto) -> str:               # cada línea con su signo: antes solo la primera, y un cambio largo no se entendía
                return "\n".join(f"{signo} {x}" for x in str(texto or "").split("\n"))
            return f"En {args.get('path')}:\n{marca('-', args.get('find'))}\n{marca('+', args.get('replace'))}"
        if name == "apply_patch":                              # HAR-A02: se muestra el parche literal que se aplicará
            return f"Parche en {args.get('path')}:\n{args.get('patch')}"
        txt = f"{name}({json.dumps(args, ensure_ascii=False)})"
        from app.security.permissions import destination_values
        dests = destination_values(args)
        if dests:                                              # AND-93: lo que se enseña son los destinos REALES de la llamada
            txt += "\nDestino(s) real(es): " + ", ".join(dests)
        return txt

    def record_shown(self, name: str, args: dict, decision: str) -> str:
        fp = self.fingerprint(name, args)
        self.audit.append({"tool": name, "shown": fp, "decision": decision, "executed": None, "match": None})
        return fp

    def verify_shown(self, name: str, args: dict) -> bool:
        """CODE-05: antes de ejecutar, ¿lo que se va a ejecutar es lo que se mostró/aprobó? Sin entrada mostrada (herramienta sin puerta) → True."""
        fp = self.fingerprint(name, args)
        for e in reversed(self.audit):
            if e["tool"] == name and e["executed"] is None:
                if fp == e["shown"]:
                    return True
                e["executed"], e["match"] = "blocked", False
                return False
        return True

    def mark_not_run(self) -> None:
        """La última acción mostrada no se ejecutará (denegada): que no se confunda con una pendiente."""
        if self.audit and self.audit[-1]["executed"] is None:
            self.audit[-1]["executed"] = "not-run"

    @staticmethod
    def grant_key(name: str, args: dict) -> tuple:
        if name in ("write_file", "edit_file", "delete", "mkdir"):
            return (name, str(args.get("path", "")))
        if name in ("copy", "move"):
            return (name, str(args.get("src", "")), str(args.get("dst", "")))
        if name in ("run_command", "cli"):
            bg = str(args.get("background", "")).strip().lower() in ("true", "1", "yes", "si", "sí")
            return (name, _cmd_key(args.get("command", ""))) + (("background",) if bg else ())   # HAR-A03: aprobar en primer plano no cubre segundo plano
        return (name, PermissionEngine.fingerprint(name, args))

    def session_allow(self, name: str, args: dict) -> None:
        self.session_grants.add(self.grant_key(name, args))

    def session_covers(self, name: str, args: dict) -> bool:
        """¿Ya aprobó el usuario ESTA acción en la sesión? Nunca con el turno contaminado, con datos externos en los argumentos ni si la política pide confirmar."""
        if self.grant_key(name, args) not in self.session_grants or self.tainted or self._from_external(args):
            return False
        if "external" in self.tool_props(name) and (self.private_read and bool(self.external_tokens)):
            return False                                        # AND-92: con la trifecta, cada salida se supervisa
        if self._commitment(name, args) is not None:              # NEW-42: un compromiso se aprueba cada vez (o lo cubre una plantilla)
            return False
        v = self._decl_verdict(name, args)
        return not (v is not None and v.action in ("ask", "deny"))

    def record_executed(self, name: str, args: dict) -> bool:
        if "private" in self.tool_props(name) and not name.startswith("mcp__"):
            self.private_read = True                           # AND-92: antes nadie lo leía ni lo escribía
        fp = self.fingerprint(name, args)
        for e in reversed(self.audit):
            if e["tool"] == name and e["executed"] is None:
                e["executed"], e["match"] = fp, fp == e["shown"]
                return e["match"]
        return True



@dataclass
class ApprovalRequest:
    id: str
    tool: str
    args: dict
    preview: str
    reason: str
    fingerprint: str
    decision: bool | None = None
    extra: dict = field(default_factory=dict)
