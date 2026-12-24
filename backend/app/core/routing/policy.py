"""policy.py — umbrales (config/routing.yaml), penalización por cambio de modelo y rutas declarativas (P23/P25)."""
from __future__ import annotations

import copy
import re
from pathlib import Path

import yaml

from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
DEFAULTS = {"v2": False, "thresholds": {"mid": 0.22, "high": 0.50, "ultra": 0.66}, "swap_margin": 0.12, "routes": []}

# PERF: estos YAML se leían y parseaban (PyYAML puro, lento) en CADA mensaje del chat. Se cachean por (ruta, mtime, tamaño):
# editar el archivo se nota en la petición siguiente. Se devuelve una copia: quien llama puede modificar el resultado.
_YAML_CACHE: dict[str, tuple[tuple[int, int], object]] = {}


def _yaml_cached(p: Path):
    st = Path(p).stat()                                   # OSError si no existe: lo trata quien llama, como antes
    firma = (st.st_mtime_ns, st.st_size)
    hit = _YAML_CACHE.get(str(p))
    if hit is None or hit[0] != firma:
        hit = (firma, safe_load(Path(p).read_text(encoding="utf-8")) or {})
        _YAML_CACHE[str(p)] = hit
    return copy.deepcopy(hit[1])


_WARNINGS: list[str] = []


def load_warnings() -> list[str]:
    """AME-012: avisos de la última `load()` (YAML malformado, umbrales inválidos…). El chat nunca falla por esto."""
    return list(_WARNINGS)


def _umbrales_validos(t) -> bool:
    try:
        v = [float(t[k]) for k in ("mid", "high", "ultra")]
    except (KeyError, TypeError, ValueError):
        return False
    return 0.0 <= v[0] <= v[1] <= v[2] <= 1.0


def load(path: Path | None = None) -> dict:
    """Config del router. YAML malformado → aviso + última configuración válida de ese fichero (o la de fábrica)."""
    cfg = dict(DEFAULTS)
    _WARNINGS.clear()
    for p in ([path] if path else [RAIZ / "config" / "routing.yaml", RAIZ / "config" / "routes.yaml"]):
        p = Path(p)
        try:
            d = _yaml_cached(p)
        except (OSError, ValueError):
            continue
        except yaml.YAMLError as e:
            hit = _YAML_CACHE.get(str(p))
            _WARNINGS.append(f"{p.name}: YAML malformado ({type(e).__name__}); "
                             + ("se usa la última configuración válida" if hit else "se usan los valores de fábrica"))
            d = copy.deepcopy(hit[1]) if hit else {}
        if not isinstance(d, dict):
            _WARNINGS.append(f"{p.name}: la raíz debe ser un mapa; se ignora")
            continue
        for k, v in d.items():
            cfg[k] = (cfg.get(k) or []) + list(v) if k == "routes" and isinstance(v, list) else v
    if not _umbrales_validos(cfg.get("thresholds")):
        _WARNINGS.append("thresholds inválidos (deben ser mid ≤ high ≤ ultra en [0,1]); se usan los de fábrica")
        cfg["thresholds"] = dict(DEFAULTS["thresholds"])
    return cfg


# AME-012: cada ajuste de config/routing.yaml y quién lo consume. Lo que no figura aquí o está en NO_OPERATIVOS se marca.
CONSUMIDOS = {
    "v2": "linear_orchestrator.decide_power", "shadow": "linear_orchestrator.decide_power",
    "thresholds": "policy.level_for", "routes": "policy.match_routes",
    "complexity": "routing.complexity.settings",
}
NO_OPERATIVOS = {"swap_margin": "se lee solo como valor por defecto; ningún código lo consume (el cambio de modelo se decide por modelo cargado)"}
_COMPLEXITY_SUB = {"enabled", "judge_band", "low_confidence", "response_low_confidence", "max_escalations", "long_context"}
_LONG_SUB = {"enabled", "min_tokens", "model"}


def audit(cfg: dict) -> dict:
    """{'operativos': [...], 'no_operativos': {clave: motivo}, 'desconocidos': [...]}; incluye subclaves de `complexity`."""
    op, no, desc = [], {}, []
    for k, v in (cfg or {}).items():
        if k in NO_OPERATIVOS:
            no[k] = NO_OPERATIVOS[k]
        elif k in CONSUMIDOS:
            op.append(k)
            if k == "complexity" and isinstance(v, dict):
                desc += [f"complexity.{x}" for x in v if x not in _COMPLEXITY_SUB]
                lc = v.get("long_context")
                desc += [f"complexity.long_context.{x}" for x in (lc if isinstance(lc, dict) else {}) if x not in _LONG_SUB]
        else:
            desc.append(k)
    return {"operativos": sorted(op), "no_operativos": no, "desconocidos": sorted(desc)}


def level_for(score: float, cfg: dict) -> str:
    t = cfg.get("thresholds") or DEFAULTS["thresholds"]
    if score < t["mid"]:
        return "low"
    if score < t["high"]:
        return "mid"
    if score < t["ultra"]:
        return "high"
    return "ultra"


_WHEN = {"has_images", "needs_tools", "min_ctx_tokens", "code", "math", "task"}
_PREFER = {"min_level", "max_level", "level", "capabilities", "tags"}
_LEVELS = ("low", "mid", "high", "ultra")


def validate_route(r) -> list[str]:
    """P25: esquema {name, match:[palabras]|regex, when:{has_images, needs_tools, min_ctx_tokens,…}, prefer:{min_level,
    max_level, level, capabilities[], tags[]}}. Validación propia (sin dependencias)."""
    if not isinstance(r, dict) or not r.get("name"):
        return ["ruta sin nombre"]
    e = []
    if not isinstance(r.get("match", []), (list, str)):
        e.append(f"{r['name']}: match debe ser lista de palabras o regex")
    if isinstance(r.get("match"), str):
        try:
            re.compile(r["match"])
        except re.error:
            e.append(f"{r['name']}: regex inválida")
    for k in (r.get("when") or {}):
        if k not in _WHEN:
            e.append(f"{r['name']}: when.{k} desconocido")
    pref = r.get("prefer")
    if isinstance(pref, str):
        pref = {"level": pref}
    for k, v in (pref or {}).items():
        if k not in _PREFER:
            e.append(f"{r['name']}: prefer.{k} desconocido")
        elif k in ("min_level", "max_level", "level") and v not in _LEVELS:
            e.append(f"{r['name']}: prefer.{k}={v} no es un nivel")
    return e


def valid_routes(cfg: dict) -> tuple[list[dict], list[str]]:
    ok, avisos = [], []
    for r in cfg.get("routes") or []:
        errs = validate_route(r)
        (avisos.extend(errs) if errs else ok.append(r))
    return ok, avisos


def _cumple_when(when: dict, f) -> bool:
    for k, v in (when or {}).items():
        if k == "has_images" and bool(f.has_image) != bool(v):
            return False
        if k == "needs_tools" and bool(f.needs_tools) != bool(v):
            return False
        if k == "min_ctx_tokens" and f.tokens < int(v):
            return False
        if k in ("code", "math", "task") and getattr(f, k) != v:
            return False
    return True


def match_routes(prompt: str, features, cfg: dict) -> list[dict]:
    rutas, _ = valid_routes(cfg)
    out = []
    for r in rutas:
        m = r.get("match")
        if isinstance(m, list) and m and not any(w.lower() in (prompt or "").lower() for w in m):
            continue
        if isinstance(m, str) and m and not re.search(m, prompt or "", re.I):
            continue
        if _cumple_when(r.get("when") or {}, features):
            out.append(r)
    return out


def match_route(prompt: str, features, cfg: dict) -> dict | None:
    """Primera ruta válida que coincide. `prefer` como texto se trata como {"level": texto}."""
    rs = match_routes(prompt, features, cfg)
    if not rs:
        return None
    r = dict(rs[0])
    pref = r.get("prefer")
    r["prefer"] = pref if isinstance(pref, str) else (pref or {}).get("level")
    r["_prefer"] = pref if isinstance(pref, dict) else {"level": pref}
    return r
