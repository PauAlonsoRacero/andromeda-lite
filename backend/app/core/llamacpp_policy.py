"""core/llamacpp_policy.py — política de seguridad del servidor llama.cpp gestionado (Adenda 4, BE-03).

Funciones puras (sin procesos, sin red, sin disco): deciden qué argumentos se aceptan y si una mejora de velocidad queda aprobada.
Reglas: loopback siempre; `--offline` siempre; sin herramientas integradas (`--tools`, `--agent`), proxy MCP ni métricas salvo
petición; solo ajustes de una lista cerrada; los modos experimentales quedan BLOQUEADOS por política (no hay ajuste que los abra).

Límite honesto: los NOMBRES de las opciones de llama-server vienen de la ficha [W506] y NO se han contrastado con un binario real
(no existe en este entorno). Están todos en las tablas de este fichero para corregirlos en un solo sitio tras la primera sonda real.
"""
from __future__ import annotations

import re
import statistics

LOOPBACK_HOSTS = ("127.0.0.1", "::1")

# Opciones prohibidas con su motivo (se rechazan aunque vengan en `extra_args`). La comparación es por prefijo de nombre largo.
BLOCKED: dict[str, str] = {
    "--tools": "herramientas integradas de llama-server: experimentales, bloqueadas por política",
    "--agent": "modo agente de llama-server: experimental, bloqueado por política",
    "--allow-unauthenticated-tools": "herramientas sin clave: bloqueado por política",
    "--webui-mcp-proxy": "proxy MCP (con CORS) de llama-server: bloqueado por política",
    "--mcp": "servidores/proxy MCP de llama-server: bloqueado por política",
    "--host": "el anfitrión lo fija el gestor (solo loopback)",
    "--port": "el puerto lo elige el gestor",
    "--api-key": "la clave la genera el gestor",
    "--ssl": "TLS lo gestiona Andromeda, no el servidor",
    "--path": "servir ficheros estáticos: bloqueado",
    "--public-path": "servir ficheros estáticos: bloqueado",
    "--api-prefix": "prefijo de API: no admitido",
    "--metrics": "las métricas se activan solo con la opción `metrics` de la configuración",
    "--slots": "la vigilancia de ranuras se activa solo bajo petición explícita",
    "--props": "permite cambiar propiedades por HTTP: bloqueado",
    "--hf": "descarga desde Hugging Face: el gestor trabaja sin red (`--offline`); descarga por IN-06/IN-01",
    "-hf": "descarga desde Hugging Face: bloqueada (sin red)",
    "--model-url": "descarga por URL: bloqueada (sin red)",
    "-mu": "descarga por URL: bloqueada (sin red)",
    "--docker-repo": "descarga: bloqueada (sin red)",
    "--models-dir": "modo enrutador (varias instancias/modelos): una sola instancia",
    "--models-preset": "modo enrutador: una sola instancia",
    "--models-max": "modo enrutador: una sola instancia",
    "--no-offline": "`--offline` es obligatorio",
    "--model": "el modelo lo fija el gestor desde el manifiesto verificado",
    "-m": "el modelo lo fija el gestor desde el manifiesto verificado",
    "--lora": "adaptadores sin manifiesto: no admitidos",
    "--control-vector": "no admitido",
}

# Ajustes libres admitidos en `extra_args` (nombre → número de valores que toma). Todo lo demás se rechaza ("no está en la lista").
ALLOWED_EXTRA: dict[str, int] = {
    "--threads": 1, "-t": 1, "--threads-batch": 1, "-tb": 1,
    "--batch-size": 1, "-b": 1, "--ubatch-size": 1, "-ub": 1,
    "--flash-attn": 1, "-fa": 1, "--no-mmap": 0, "--mlock": 0, "--jinja": 0, "--no-jinja": 0,
    "--reasoning-format": 1, "--check-tensors": 0, "--cpu-moe": 0, "--n-cpu-moe": 1,
}

KV_TYPES = ("f16", "q8_0", "q4_0")                    # f16 = por defecto (no necesita aprobación)
_FLAG = re.compile(r"^--?[A-Za-z]")


def _blocked_reason(name: str) -> str | None:
    base = name.split("=", 1)[0]
    for k, why in BLOCKED.items():
        if k.startswith("--"):
            if base == k or base.startswith(k + "-") or (k == "--mcp" and base.startswith("--mcp")):
                return why
        elif base == k:
            return why
    return None


def validate_extra_args(args) -> tuple[list[str], list[dict]]:
    """(argumentos aceptados, rechazados[{arg, reason}]). Nunca lanza. Solo lista cerrada; el resto se rechaza con motivo."""
    ok: list[str] = []
    rej: list[dict] = []
    toks = [str(a) for a in (args or [])]
    i = 0
    while i < len(toks):
        t = toks[i]
        if not _FLAG.match(t):
            rej.append({"arg": t, "reason": "valor suelto sin opción: ignorado"})
            i += 1
            continue
        name = t.split("=", 1)[0]
        why = _blocked_reason(t)
        n = ALLOWED_EXTRA.get(name)
        if why is None and n is None:
            why = "opción fuera de la lista admitida"
        take = n if n is not None else 0
        if "=" in t:
            take = 0
        vals = toks[i + 1:i + 1 + take]
        if why is None and (len(vals) < take or any(_FLAG.match(v) for v in vals)):
            why = "falta el valor de la opción"
        if why is not None:
            rej.append({"arg": t, "reason": why})
            # un valor que acompaña a una opción rechazada (`--tools shell`) también se descarta, no queda como argumento suelto
            i += 1
            while i < len(toks) and not _FLAG.match(toks[i]):
                rej.append({"arg": toks[i], "reason": "valor de una opción rechazada"})
                i += 1
            continue
        ok.extend([t] + vals)
        i += 1 + take
    return ok, rej


def is_loopback(host: str) -> bool:
    return str(host).strip().strip("[]") in LOOPBACK_HOSTS


def check_final_argv(argv: list[str]) -> list[str]:
    """Auditoría de la línea de comandos YA construida: problemas (lista vacía = cumple la plantilla segura)."""
    p: list[str] = []
    a = [str(x) for x in argv]
    if "--offline" not in a:
        p.append("falta --offline")
    hosts = [a[i + 1] if i + 1 < len(a) else "" for i, t in enumerate(a) if t == "--host"]
    hosts += [t.split("=", 1)[1] for t in a if t.startswith("--host=")]          # AUD-S: TODAS las apariciones (la última manda en llama-server)
    if not hosts or not all(is_loopback(h) for h in hosts):
        p.append("el anfitrión no es loopback")
    for t in a[1:]:
        if _FLAG.match(t) and t not in ("--host", "--port", "--model", "--offline", "--ctx-size", "--n-gpu-layers", "--parallel",
                                        "--sleep-idle-seconds", "--fit", "--fit-target", "--cache-type-k", "--cache-type-v",
                                        "--model-draft", "--draft-max", "--metrics", "--cache-ram") and t.split("=")[0] not in ALLOWED_EXTRA:
            p.append(f"opción no prevista: {t}")
        if t.split("=")[0] in ("--tools", "--agent", "--allow-unauthenticated-tools") or t.startswith("--mcp") or t.startswith("--webui-mcp"):
            p.append(f"opción experimental bloqueada: {t}")
    if "--api-key" in a:
        p.append("la clave no debe ir en la línea de comandos (se pasa por entorno)")
    return p


# --- mejoras de velocidad: solo con medición propia por modelo -------------------------------------------------------------

def evaluate_measurement(baseline: dict, candidate: dict, *, min_gain: float = 0.05, min_samples: int = 3, quality_tol: float = 0.02) -> dict:
    """Compara una opción con la línea base del MISMO modelo. Entradas: `{"tps": [tokens/s por repetición], "quality": float|None}`.
    Aprobada solo si la mediana de tokens/s mejora al menos `min_gain`, hay `min_samples` repeticiones en ambas y la calidad (si se midió
    en ambas) no baja más de `quality_tol`. Peor o sin diferencia → «discarded». Sin calidad medida → aprobada «sin calidad medida»."""
    def _tps(d):
        v = [float(x) for x in (d or {}).get("tps", []) if isinstance(x, (int, float)) and x > 0]
        return v

    b, c = _tps(baseline), _tps(candidate)
    if len(b) < min_samples or len(c) < min_samples:
        return {"approved": False, "reason": f"mediciones insuficientes (mínimo {min_samples} por lado)", "gain": None}
    mb, mc = statistics.median(b), statistics.median(c)
    gain = mc / mb - 1.0
    qb, qc = (baseline or {}).get("quality"), (candidate or {}).get("quality")
    if isinstance(qb, (int, float)) and isinstance(qc, (int, float)) and qc < qb - quality_tol:
        return {"approved": False, "reason": f"calidad peor ({qc:.3f} frente a {qb:.3f})", "gain": round(gain, 4)}
    if gain < min_gain:
        return {"approved": False, "reason": ("más lenta" if gain < 0 else "sin mejora suficiente") + f" ({gain * 100:+.1f} %)", "gain": round(gain, 4)}
    nota = "" if isinstance(qb, (int, float)) and isinstance(qc, (int, float)) else " (calidad sin medir)"
    return {"approved": True, "reason": f"mejora {gain * 100:+.1f} % de tokens/s{nota}", "gain": round(gain, 4)}


def fit_check(model_bytes: int, free_bytes: int | None, margin_bytes: int, overhead: float = 1.15) -> tuple[bool, str]:
    """¿Cabe el modelo dejando margen de memoria? `free_bytes=None` (no medible) → no se puede asegurar: se rechaza."""
    if free_bytes is None:
        return False, "no se pudo medir la memoria libre"
    need = int(model_bytes * overhead) + int(margin_bytes)
    if need > free_bytes:
        return False, f"memoria insuficiente: hacen falta ~{need >> 20} MiB (modelo + margen) y hay {free_bytes >> 20} MiB libres"
    return True, "ok"
