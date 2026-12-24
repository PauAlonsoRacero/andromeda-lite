"""recipes.py — recetas sobre señales y modelos virtuales (P34). Reglas AND/OR/NOT; acciones choose/require/cascade/
force_local/attach/verify. Validación propia (sin dependencias): lo inválido se ignora y se avisa."""
from __future__ import annotations

from pathlib import Path


from app.platform_support.fastyaml import safe_load
from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
ACCIONES = {"choose", "require", "cascade", "force_local", "attach", "verify"}
VIRTUALES_DEF = {"andromeda/auto": "auto", "andromeda/fast": "fast", "andromeda/code": "code",
                 "andromeda/private": "private", "andromeda/vision": "vision"}


def _get(signals: dict, path: str):
    nombre, *resto = path.split(".")
    s = signals.get(nombre)
    v = s.value if s is not None else None
    for k in resto:
        v = v.get(k) if isinstance(v, dict) else None
    return v


def cond(c, signals: dict) -> bool:
    if isinstance(c, dict):
        if "all" in c:
            return all(cond(x, signals) for x in c["all"])
        if "any" in c:
            return any(cond(x, signals) for x in c["any"])
        if "not" in c:
            return not cond(c["not"], signals)
        v = _get(signals, c.get("signal", ""))
        if "eq" in c:
            return v == c["eq"]
        if "gt" in c:
            return isinstance(v, (int, float)) and v > c["gt"]
        if "lt" in c:
            return isinstance(v, (int, float)) and v < c["lt"]
        if "truthy" in c:
            return bool(v) == bool(c["truthy"])
    return False


def validate(recipe: dict) -> list[str]:
    e = []
    if not isinstance(recipe, dict) or not recipe.get("name"):
        return ["receta sin nombre"]
    if "when" not in recipe:
        e.append(f"{recipe['name']}: falta when")
    for a in (recipe.get("do") or {}):
        if a not in ACCIONES:
            e.append(f"{recipe['name']}: acción desconocida «{a}»")
    lvl = (recipe.get("do") or {}).get("choose")
    if lvl and lvl not in ("low", "mid", "high", "ultra") and "/" not in str(lvl) and ":" not in str(lvl):
        e.append(f"{recipe['name']}: choose debe ser un nivel o un modelo")
    if ((recipe.get("do") or {}).get("cascade") or {}).get("max_up", 1) > 1:
        e.append(f"{recipe['name']}: cascade.max_up no puede pasar de 1")
    return e


def load(path: Path | None = None) -> tuple[list[dict], list[str]]:
    p = path or RAIZ / "config" / "recipes.yaml"
    try:
        data = safe_load(Path(p).read_text(encoding="utf-8")) or {}
    except (OSError, ValueError) as exc:
        return [], [f"recipes.yaml ilegible: {exc}"]
    ok, avisos = [], []
    for r in data.get("recipes") or []:
        errs = validate(r)
        (avisos.extend(errs) if errs else ok.append(r))
    return ok, avisos


def virtual_models(path: Path | None = None) -> dict[str, str]:
    p = path or RAIZ / "config" / "virtual_models.yaml"
    try:
        return {**VIRTUALES_DEF, **((safe_load(Path(p).read_text(encoding="utf-8")) or {}).get("virtual_models") or {})}
    except (OSError, ValueError):
        return dict(VIRTUALES_DEF)


def pick(signals: dict, recipes: list[dict], only: str | None = None) -> dict | None:
    """Primera receta que se cumple (o la receta pedida por un modelo virtual)."""
    for r in recipes:
        if only and r["name"] != only:
            continue
        if only or cond(r.get("when"), signals):
            return r
    return None
