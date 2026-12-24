"""defaults.py — modelo por defecto y «qué cabe» según la memoria (Fase 6.2/6.3). La tabla vive en config/models_default.yaml.

Honestidad: las cifras de memoria son ESTIMACIONES con margen (`uncertain` siempre True); los pesos de la tabla no se han probado
en 12/16 GB; el 70 % de la memoria unificada de Apple Silicon es una suposición que hay que verificar en el equipo.
"""
from __future__ import annotations

from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config
import platform
from dataclasses import dataclass, field
from pathlib import Path

APPLE_UNIFIED_FRACTION = 0.70          # SUPOSICIÓN (maestro 6.3): comprobar con `sysctl iogpu.wired_limit_mb` / en el equipo
MARGIN_FRACTION = 0.10
MARGIN_FIXED_GB = 0.5


def load_table(path: Path | str | None = None) -> dict:
    p = Path(path) if path else bundle_config() / "models_default.yaml"
    return safe_load(p.read_text(encoding="utf-8"))


@dataclass
class Budget:
    gb: float
    kind: str                 # vram | unified | ram
    note: str = ""
    uncertain: bool = True


def memory_budget(hw, machine: str | None = None) -> Budget:
    """VRAM de la GPU (mayor GPU: repartir un modelo entre varias no es fiable); en Apple Silicon el 70 % de la RAM unificada;
    sin GPU, la mitad de la RAM disponible (CPU)."""
    machine = (machine or platform.machine()).lower()
    accel = (getattr(hw, "acceleration", "") or "").lower()
    gpus = getattr(hw, "gpus", None) or []
    if accel == "metal" or (getattr(hw, "os", "") == "Darwin" and machine == "arm64"):
        return Budget(round(hw.ram_total_gb * APPLE_UNIFIED_FRACTION, 1), "unified",
                      f"{int(APPLE_UNIFIED_FRACTION * 100)} % de la memoria unificada: SUPOSICIÓN, verifícalo en el equipo")
    if accel in ("cuda", "rocm") and gpus:
        best = max(float(g.get("vram_total_gb", 0) or 0) for g in gpus)
        return Budget(best or float(hw.total_vram_gb), "vram", "VRAM de la mayor GPU" + (" (hay varias GPU: no se suman)" if len(gpus) > 1 else ""))
    return Budget(round(float(getattr(hw, "ram_available_gb", 0)) * 0.5, 1), "ram", "sin GPU: mitad de la RAM disponible; irá lento")


def pick_default(budget_gb: float, installed: dict[str, float] | None = None, table: dict | None = None, *,
                 machine_key: str | None = None, profile: str = "agente", calibrated: dict | None = None) -> dict:
    """Fila de la tabla para ese presupuesto; si su peso no cabe en `max_weight_fraction`, el mayor INSTALADO que quepa.

    MOD-03: con `machine_key` (ver `models.calibration.hw_key`) y una calibración MEDIDA en ese mismo equipo, manda la calibración
    (`source="calibrated"`, `verified=True`); en cualquier otro equipo se usa la tabla, que sigue siendo hipótesis."""
    t = table or load_table()
    frac = float(t.get("max_weight_fraction", 0.6))
    limit = budget_gb * frac
    row = next((r for r in t["rows"] if r["min_gb"] <= budget_gb < r["max_gb"]), t["rows"][0])
    out = {"model": row["model"], "size_gb": row["size_gb"], "license": row.get("license", ""), "verified": bool(row.get("verified")),
           "license_checked": bool(row.get("license_checked")), "download_gb": row["size_gb"], "source": "table", "limit_gb": round(limit, 1),
           "note": row.get("note", "")}
    installed = installed or {}
    if row["model"] in installed:
        out.update(source="installed", download_gb=0.0)
    if row["size_gb"] > limit:                          # la fila no cabe con holgura: usa lo que ya tengas
        fits = {m: s for m, s in installed.items() if s <= limit}
        if fits:
            m = max(fits, key=fits.get)
            out.update(model=m, size_gb=fits[m], source="installed", download_gb=0.0, note="la fila de la tabla no cabe con holgura; es el mayor instalado que cabe")
        else:
            out["note"] = "AVISO: ni la fila de la tabla ni nada instalado cabe con holgura en tu memoria"
    if machine_key:
        from app.models import calibration as cal
        c = cal.lookup(machine_key, profile, calibrated)
        if c and c["model"]:
            if c["model"] != row["model"]:
                out.update(license="", license_checked=False)           # la licencia de la fila NO es la de este modelo: se avisa
            out.update(model=c["model"], size_gb=c.get("size_gb") or out["size_gb"], source="calibrated", verified=True, download_gb=0.0 if c["model"] in installed else (c.get("size_gb") or out["download_gb"]),
                       note="calibrado con mediciones reales de ESTE equipo: " + "; ".join(c.get("evidence", [])[:3]))
    out["unverified"] = "no verificado en 12/16 GB" if not out["verified"] else ""
    # 8.2: solo se recomienda sin aviso un modelo cuya licencia se LEYÓ en el LICENSE oficial
    out["license_warning"] = "" if out["license_checked"] else "licencia NO leída del LICENSE oficial: compruébala antes de usarlo en un proyecto comercial"
    return out


def context_warning(model: str, ctx: int, table: dict | None = None) -> str:
    """8.8: aviso si el contexto está por debajo del que recomienda la ficha del modelo (medir con el autotest, no creer la ficha)."""
    t = table or load_table()
    name = model.lower()
    for fam, minimo in (t.get("thinking_min_ctx") or {}).items():
        if fam in name and ctx < int(minimo):
            return f"contexto bajo ({ctx}) para este modelo «thinking»: su ficha recomienda ≥{int(minimo)}; puede degradar el razonamiento (sin medir aquí)"
    return ""


def kv_cache_gb(params_b: float, ctx: int, kv_type: str = "f16") -> float:
    """Estimación MUY aproximada de la caché KV (depende de capas, cabezas y GQA, que no conocemos aquí):
    ~0,11 GB por 1k tokens por cada 10B de parámetros en f16. q8_0 ≈ la mitad. SIN CERTEZA."""
    per_1k = 0.11 * (params_b / 10.0)
    f = {"f16": 1.0, "q8_0": 0.5, "q4_0": 0.27}.get(kv_type, 1.0)
    return per_1k * (ctx / 1000.0) * f


@dataclass
class Fit:
    verdict: str              # cabe | justo | no_cabe
    need_gb: float
    budget_gb: float
    uncertain: bool = True
    detail: str = ""
    warnings: list[str] = field(default_factory=list)


def fits(weights_gb: float, params_b: float, ctx: int, budget_gb: float, kv_type: str = "f16") -> Fit:
    kv = kv_cache_gb(params_b, ctx, kv_type)
    base = weights_gb + kv
    need = base * (1 + MARGIN_FRACTION) + MARGIN_FIXED_GB
    if need <= budget_gb * 0.9:
        v = "cabe"
    elif need <= budget_gb:
        v = "justo"
    else:
        v = "no_cabe"
    return Fit(v, round(need, 1), round(budget_gb, 1), True,
               f"pesos {weights_gb:.1f} GB + caché KV ~{kv:.1f} GB a {ctx} tokens + margen; estimación SIN CERTEZA")


def model_warnings(model: str, quant: str | None, table: dict | None = None) -> list[str]:
    t = table or load_table()
    name = model.lower()
    w: list[str] = []
    q = (quant or "").upper()
    if any(f in name for f in t.get("hybrid_families", [])):
        w.append("familia híbrida: la caché del prefijo se invalida con cualquier cambio de prefijo; mantén el prompt estable")
    if "Q4" in q and any(f in name for f in t.get("quant_sensitive", [])):
        w.append("esta familia pierde bastante en Q4_K_M; prueba Q5_K_M o QAT y compara con el autotest")
    return w


def recommend_from_autotest(candidates: list[dict], budget_gb: float, *, max_fail_rate: float = 0.25) -> dict | None:
    """Recomienda según el AUTOTEST (1.1), no según una lista: entre los que caben, el de menor tasa de fallo ≤ umbral; empate → el mayor.
    `candidates`: [{model, size_gb, fail_rate|None}]. Sin autotest (None) no se recomienda: se pide ejecutarlo. Umbral a calibrar."""
    ok = [c for c in candidates if c.get("fail_rate") is not None and c["size_gb"] <= budget_gb * 0.6 and c["fail_rate"] <= max_fail_rate]
    if not ok:
        return None
    return sorted(ok, key=lambda c: (c["fail_rate"], -c["size_gb"]))[0]


def conservative_profile(hw) -> dict:
    """Perfil conservador (6.1): flash attention automático donde exista, KV f16 (q8_0 opcional, q4_0 nunca por defecto),
    decodificación especulativa desactivada, num_parallel=1."""
    accel = (getattr(hw, "acceleration", "") or "").lower()
    env = {"OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1"}      # Lite: una IA cada vez, que lo haga cumplir el motor (solo se recomienda; no se toca el Ollama de la persona)
    if accel in ("cuda", "rocm", "metal"):
        env["OLLAMA_FLASH_ATTENTION"] = "1"
    return {"env": env, "kv_cache_type": "f16", "kv_optional": "q8_0", "kv_never_default": "q4_0", "speculative_decoding": False,
            "stable_prefix": True}
