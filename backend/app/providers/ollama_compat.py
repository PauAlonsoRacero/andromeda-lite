"""ollama_compat.py — qué funciones necesitan qué versión de Ollama, y qué cambia al actualizar (§4.13).

Cada mínimo lleva su origen. Los marcados «notas de versión» se comprobaron el 19-oct-2026 en
github.com/ollama/ollama/releases/tag/<versión>; `verified=False` significa que NO se ha comprobado y se detecta
probando el servidor, no por número de versión.

«Modelo no admitido» es un resultado normal (se explica en llano), no un error.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class Feature:
    key: str
    label: str
    minimum: tuple[int, ...] | None
    verified: bool
    fallback: str          # qué hace Andromeda si falta


FEATURES = [
    Feature("tools", "herramientas del agente (llamadas nativas)", (0, 3, 0), True,
            "el agente usa el modo estructurado (JSON), más limitado"),
    Feature("embed", "memoria semántica (/api/embed)", (0, 3, 4), True,
            "la memoria busca por palabras en vez de por significado"),
    Feature("structured", "salidas estructuradas (JSON Schema)", (0, 5, 0), True,
            "el extractor de memoria con modelo y la prueba de fiabilidad se desactivan"),
    Feature("thinking", "razonamiento (parámetro think)", (0, 9, 0), True,
            "los modelos que razonan lo hacen sin separar el pensamiento de la respuesta"),
    Feature("capabilities", "capacidades del modelo en /api/show", None, False,
            "se asume un modelo de chat normal y se usa el modo estructurado para herramientas"),
]

# Avisos informativos por versión (qué cambia para ti si actualizas o ya tienes esa versión).
NOTAS = [
    ((0, 35, 1), "Desde la 0.35.1 los modelos «decision» declaran sólo esa capacidad: Andromeda no los ofrece en el selector de chat (F50)."),
    ((0, 40, 0), "Desde la 0.40.0 los modelos compatibles corren en MLX por defecto en Apple Silicon (otras reglas de memoria y rendimiento)."),
    ((0, 40, 2), "Desde la 0.40.2 Ollama actualiza en segundo plano los modelos que ya tienes y conserva copias de seguridad temporales: "
                 "ocupan disco hasta que una versión futura las borre. Si luego bajas a una versión anterior a la 0.40 hay que volver a descargar esos modelos."),
    ((0, 40, 9), "Desde la 0.40.9 Ollama ejecuta los modelos de decisión d3 (API /v1/systemone). Andromeda los guarda en la biblioteca pero no los "
                 "ofrece para chatear."),
]


def parse_version(v: str | None) -> tuple[int, ...] | None:
    m = re.match(r"\s*v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def assess(version: str | None) -> dict:
    """Resultado para mostrar: qué funciona con esta versión, qué no, y avisos en lenguaje llano."""
    ver = parse_version(version)
    out: dict = {"version": version, "known": ver is not None, "features": {}, "warnings": [], "notes": []}
    if ver is None:
        out["warnings"].append("No se pudo leer la versión de tu Ollama: Andromeda comprobará cada función probándola.")
    for f in FEATURES:
        ok = True if f.minimum is None or ver is None else ver >= f.minimum
        out["features"][f.key] = {"ok": ok, "minimum": ".".join(map(str, f.minimum)) if f.minimum else None,
                                  "verified": f.verified, "label": f.label}
        if not ok:
            out["warnings"].append(f"Tu Ollama ({version}) es anterior a {'.'.join(map(str, f.minimum))}: "
                                   f"no hay {f.label}; {f.fallback}.")
    if ver is not None:
        out["notes"] = [t for (m, t) in NOTAS if ver >= m]
        futuras = [t for (m, t) in NOTAS if ver < m]
        if futuras:
            out["if_you_update"] = futuras
    return out


async def fetch_version(base_url: str, timeout: float = 3.0) -> str | None:
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as c:
            r = await c.get(f"{base_url.rstrip('/')}/api/version")
            return str(r.json().get("version")) if r.status_code == 200 else None
    except Exception:                                    # noqa: BLE001
        return None


# ── Aceleración (Fase 16.1 / 21): qué motor es PROBABLE y qué se puede afirmar ───────────────────────────────────────────────
# Fuente del umbral: blog oficial de Ollama sobre MLX («más de 32 GB» de memoria unificada), leído el 30-oct-2026; es una HIPÓTESIS
# hasta medirla en cada equipo. La app no puede ver qué backend usa Ollama: solo si el modelo está en GPU (/api/ps) y su versión.
MLX_MIN_GB_EXCLUSIVE = 32


def accel_advice(os_name: str | None, machine: str | None, ram_gb: float | None, ps_models: list[dict] | None = None,
                 version: str | None = None, gpu_names: list[str] | None = None) -> dict:
    """Avisos en claves estables (la interfaz las traduce). Nunca afirma el backend: `backend` es siempre 'unknown' o 'probable_*'."""
    osn = (os_name or "").lower()
    mach = (machine or "").lower()
    ver = parse_version(version)
    notes: list[dict] = []
    out: dict = {"os": osn or None, "backend": "unknown", "notes": notes}
    apple_silicon = osn in ("darwin", "macos") and mach in ("arm64", "aarch64")
    if apple_silicon:
        if ram_gb is None:
            notes.append({"code": "mlx_unknown_ram", "severity": "info"})
        elif ram_gb > MLX_MIN_GB_EXCLUSIVE and ver is not None and ver >= (0, 40, 0):
            out["backend"] = "probable_mlx"
            notes.append({"code": "mlx_probable", "severity": "info", "ram_gb": round(ram_gb, 1)})
        elif ram_gb <= MLX_MIN_GB_EXCLUSIVE:
            out["backend"] = "probable_metal"
            notes.append({"code": "mlx_below_threshold", "severity": "info", "ram_gb": round(ram_gb, 1), "threshold_gb": MLX_MIN_GB_EXCLUSIVE})
        notes.append({"code": "backend_not_verifiable", "severity": "info"})      # honestidad: la app no lo puede comprobar
    elif osn == "windows":
        out["backend"] = "llama_cpp"
        notes.append({"code": "win_no_npu", "severity": "info"})
        if not gpu_names:
            notes.append({"code": "win_no_gpu_detected", "severity": "warn"})
    for m in ps_models or []:
        size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
        if size > 0 and vram == 0 and osn in ("windows", "darwin", "macos", "linux"):
            notes.append({"code": "model_on_cpu", "severity": "warn", "model": m.get("name") or m.get("model")})
        elif size > 0 and 0 < vram < size * 0.995:
            notes.append({"code": "model_split_cpu_gpu", "severity": "warn", "model": m.get("name") or m.get("model"),
                          "gpu_pct": round(100.0 * vram / size, 1)})
    cargados = [m for m in (ps_models or []) if int(m.get('size') or 0) > 0]
    if len(cargados) > 1:        # Lite = una IA cada vez (21.3): si el motor tiene dos residentes, se avisa; no se descarga nada por la persona
        notes.append({'code': 'multiple_models_loaded', 'severity': 'warn', 'n': len(cargados)})
    return out
