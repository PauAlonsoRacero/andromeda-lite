"""model_gamas.py — GAMAS de modelo (bajo · medio · alto · extremo), LEGADO y estado de medición (lote CATALOGO-GAMAS-01DIC).

GAMA de un modelo = tramo de la MEMORIA NECESARIA A 8K de contexto, calculada con el mismo estimador que «qué cabe» (models/defaults.py:
pesos + caché KV a 8192 tokens, +10 % + 0,5 GB). Pesos = `size_gb` de la ficha (descarga real) o params × 0,65 (Q4). Nunca se escribe a
mano por modelo: la única vía es `gama` + `gama_motivo` en la ficha (excepción anotada; hoy ninguna).

  bajo     ≤ 8 GB   GPU de 8 GB (Windows) y equipos de 8–16 GB de RAM.
  medio    ≤ 16 GB  GPU de 12–16 GB, Mac de 16–24 GB.          Hueco en el catálogo entre 13,5 (deepseek-coder-v2:16b) y 16,8 (gpt-oss:20b).
  alto     ≤ 30 GB  GPU de 24–32 GB, Mac de 32–48 GB.          Hueco entre 29,7 (flint:40b, MEDIDO en el Mac de 48 GB) y 34,6 (nemotron3:33b).
  extremo  > 30 GB  64 GB o más; en un Mac de 48 GB (36 GB para modelos) cabe sin margen.
Los PARÁMETROS ACTIVOS (MoE) no cambian la gama: todos los expertos residen en memoria; solo cambian la velocidad (`active_b`, ya usada
por la estimación de tok/s del catálogo). La gama del EQUIPO es la más alta cuyo modelo MEDIANO (vigente, sin embeddings) «cabe» en su
memoria para modelos (la misma que usa `recommend`: VRAM o 75 % de la RAM unificada) con la regla de models/defaults.fits (necesidad ≤
90 % de la memoria); `caben` = gamas con algún modelo que entra aunque sea justo; `sin_margen` = las que entran solo así, por encima
de la del equipo (p. ej. un Mac de 48 GB = gama alta, con la extrema sin margen).

LEGADO: familias con una generación nueva en la biblioteca de Ollama (tabla `SUCESORES`, conocimiento de familias, no mediciones). Un
modelo de legado sigue funcionando si está instalado (con sus mediciones), pero no se recomienda ni es valor por defecto. Su `sucesor` es
el modelo de la familia nueva más cercano en memoria; si la familia no tiene sucesor en Ollama, `reemplazo` = el vigente de la misma
gama con capacidades en común más cercano en memoria (otra familia; se rotula).
ESTADO: «medido» (está en config/skills/llm/perfiles-modelos.json), «sin medir» o «legado». `hipotesis_familia`: perfil MEDIDO de un
modelo de la misma familia, solo como hipótesis rotulada hasta medir (no cambia el modo de herramientas, que sigue core/tool_profile).
Etiquetas ya traducidas a los 6 idiomas de la interfaz (sin claves i18n nuevas).
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from app.platform_support.paths import bundle_config

GAMAS = ("bajo", "medio", "alto", "extremo")
LIMITES_GB = {"bajo": 8.0, "medio": 16.0, "alto": 30.0}          # techo incluido; extremo = por encima de 30
CONTEXTO_REF = 8192
HOLGURA_EQUIPO = 0.9                                              # = umbral «cabe» de models/defaults.fits
_RAIZ = bundle_config().parent
_PERFILES = _RAIZ / "config" / "skills" / "llm" / "perfiles-modelos.json"

ETIQUETAS = {
    "bajo": {"es": "Gama baja", "en": "Low range", "ca": "Gamma baixa", "fr": "Gamme basse", "de": "Einstiegsklasse", "zh": "入门档"},
    "medio": {"es": "Gama media", "en": "Mid range", "ca": "Gamma mitjana", "fr": "Milieu de gamme", "de": "Mittelklasse", "zh": "中档"},
    "alto": {"es": "Gama alta", "en": "High range", "ca": "Gamma alta", "fr": "Haut de gamme", "de": "Oberklasse", "zh": "高档"},
    "extremo": {"es": "Gama extrema", "en": "Extreme range", "ca": "Gamma extrema", "fr": "Gamme extrême", "de": "Extremklasse", "zh": "旗舰档"},
}
ESTADOS = {
    "medido": {"es": "Medido", "en": "Measured", "ca": "Mesurat", "fr": "Mesuré", "de": "Gemessen", "zh": "已测量"},
    "sin medir": {"es": "Sin medir", "en": "Not measured", "ca": "Sense mesurar", "fr": "Non mesuré", "de": "Nicht gemessen", "zh": "未测量"},
    "legado": {"es": "Legado", "en": "Legacy", "ca": "Llegat", "fr": "Ancienne génération", "de": "Altgeneration", "zh": "旧版"},
}
EQUIPO = {"es": "Tu equipo: {g}", "en": "Your computer: {g}", "ca": "El teu equip: {g}", "fr": "Votre ordinateur : {g}",
          "de": "Ihr Computer: {g}", "zh": "你的电脑：{g}"}

# Familia antigua (nombre base, antes de «:») → familias nuevas en la biblioteca de Ollama (verificadas el 30-nov en core/model_candidates).
# None = sin sucesor de la misma casa en Ollama: se busca reemplazo vigente de la misma gama.
SUCESORES: dict[str, tuple[str, ...] | None] = {
    "gemma3": ("gemma4",), "gemma2": ("gemma4",), "codegemma": None,
    "phi3.5": ("phi4-mini",), "phi3": ("phi4-mini",),
    "qwen3": ("qwen3.5",), "qwen2.5": ("qwen3.5",), "qwen2": ("qwen3.5",),
    "qwen2.5-coder": ("qwen3.6", "qwen3.5"), "qwen3-coder": ("qwen3.6",), "qwen2.5vl": ("qwen3-vl",),
    "granite3.3": ("granite4.1",), "granite3.2": ("granite4.1",), "granite3.1-dense": ("granite4.1",), "granite4": ("granite4.1",),
    "mistral": None, "mistral-nemo": None, "ministral": None, "mixtral": None,
    "devstral": None,
    # 15-dic: retirados de la biblioteca por estar superados en su tier (ver model_candidates). Siguen funcionando si están instalados;
    # el sustituto es el vigente de la misma gama con capacidades en común (no hay generación nueva de la misma casa en el catálogo).
    "ministral-3": None, "devstral-small-2": None, "laguna-xs.2": None,
    "llama3.1": None, "llama3.2": None, "llama3.3": None, "llama3.2-vision": None, "llava": None, "codellama": None,
    "deepseek-r1": None, "deepseek-coder-v2": None, "smollm2": None,
}
_cache: dict = {}


def base(name: str) -> str:
    return str(name or "").split(":", 1)[0].strip().lower()


def _norm(name: str) -> str:
    n = str(name or "").strip().lower()
    return n[:-7] if n.endswith(":latest") else n


def medidos() -> dict:
    """Perfiles MEDIDOS (config/skills/llm/perfiles-modelos.json), por nombre normalizado. Releído si cambia el archivo."""
    try:
        mt = _PERFILES.stat().st_mtime_ns
    except OSError:
        return {}
    if _cache.get("mt") != mt:
        try:
            _cache.update(mt=mt, data=json.loads(_PERFILES.read_text(encoding="utf-8")).get("modelos") or {})
        except (OSError, ValueError):
            _cache.update(mt=mt, data={})
    return _cache["data"]


def memoria_8k(m: dict) -> float:
    from app.models.defaults import MARGIN_FIXED_GB, MARGIN_FRACTION, kv_cache_gb
    p = float(m.get("params_b") or 0)
    pesos = float(m.get("size_gb") or round(p * 0.65, 2))
    return round((pesos + kv_cache_gb(p, CONTEXTO_REF)) * (1 + MARGIN_FRACTION) + MARGIN_FIXED_GB, 1)


def gama_por_memoria(gb: float) -> str:
    for g in GAMAS[:-1]:
        if gb <= LIMITES_GB[g]:
            return g
    return "extremo"


def gama_de(m: dict) -> str:
    if m.get("gama") in GAMAS and m.get("gama_motivo"):          # excepción anotada en la ficha
        return m["gama"]
    return gama_por_memoria(memoria_8k(m))


def es_legado(name: str) -> bool:
    return base(name) in SUCESORES


def _es_chat(m: dict) -> bool:
    return "embedding" not in set(m.get("tags") or [])


def vigentes(catalog: list[dict]) -> list[dict]:
    return [m for m in catalog if not es_legado(m["name"]) and _es_chat(m)]


def sustituto(m: dict, catalog: list[dict]) -> dict | None:
    """{name, via: familia|misma_gama} para un modelo de legado; None si no es legado o no hay nada razonable."""
    if not es_legado(m["name"]):
        return None
    mem = memoria_8k(m)
    fams = SUCESORES.get(base(m["name"]))
    if fams:
        cand = [c for c in catalog if base(c["name"]) in fams]
        if cand:
            c = min(cand, key=lambda c: (abs(memoria_8k(c) - mem), -memoria_8k(c), c["name"]))
            return {"name": c["name"], "via": "familia"}
    tags = set(m.get("tags") or [])
    g = gama_de(m)
    cand = [c for c in vigentes(catalog) if gama_de(c) == g and tags & set(c.get("tags") or []) and c.get("verified", True)]
    if not cand:
        return None
    c = min(cand, key=lambda c: (abs(memoria_8k(c) - mem), c["name"]))
    return {"name": c["name"], "via": "misma_gama"}


def estado(name: str) -> str:
    if es_legado(name):
        return "legado"
    return "medido" if _norm(name) in medidos() else "sin medir"


def hipotesis_familia(name: str) -> dict | None:
    """Perfil medido de OTRO modelo de la misma familia (nombre base), como hipótesis rotulada. None si este está medido o no hay."""
    med = medidos()
    if _norm(name) in med:
        return None
    for k, p in sorted(med.items()):
        if base(k) == base(name):
            return {"desde": k, "clase": p.get("clase"), "formato_herramientas": p.get("formato_herramientas"),
                    "formato_code": p.get("formato_code"), "nota": "hipótesis de familia hasta medir este modelo"}
    return None


def anotar(m: dict, catalog: list[dict] | None = None) -> dict:
    """Campos de gama/estado para la API (no modifica `m`)."""
    if catalog is None:
        from app.models.catalog import CATALOG as catalog
    g, est = gama_de(m), estado(m["name"])
    out = {"gama": g, "gama_label": ETIQUETAS[g], "memoria_8k_gb": memoria_8k(m), "estado": est, "estado_label": ESTADOS[est],
           "legado": est == "legado"}
    if est == "legado":
        out["sustituto"] = sustituto(m, catalog)
    elif est == "sin medir" and (h := hipotesis_familia(m["name"])):
        out["hipotesis_familia"] = h
    return out


def medianas(catalog: list[dict]) -> dict[str, float]:
    por: dict[str, list[float]] = {g: [] for g in GAMAS}
    for m in vigentes(catalog):
        por[gama_de(m)].append(memoria_8k(m))
    return {g: round(statistics.median(v), 1) for g, v in por.items() if v}


def gama_equipo(memory_gb: float, catalog: list[dict] | None = None) -> dict:
    if catalog is None:
        from app.models.catalog import CATALOG as catalog
    mem = float(memory_gb or 0)
    med = medianas(catalog)
    g = "bajo"
    for x in GAMAS:
        if x in med and med[x] <= mem * HOLGURA_EQUIPO:
            g = x
    minimos: dict[str, float] = {}
    for m in vigentes(catalog):
        k = gama_de(m)
        minimos[k] = min(minimos.get(k, 1e9), memoria_8k(m))
    caben = [x for x in GAMAS if minimos.get(x, 1e9) <= mem]
    return {"id": g, "label": ETIQUETAS[g], "phrase": {k: v.format(g=ETIQUETAS[g][k]) for k, v in EQUIPO.items()},
            "memory_gb": round(mem, 1), "caben": caben, "sin_margen": [x for x in caben if GAMAS.index(x) > GAMAS.index(g)],
            "medianas_gb": med}


def criterios() -> dict:
    return {"contexto_ref": CONTEXTO_REF, "limites_gb": LIMITES_GB,
            "medida": "memoria a 8k = (pesos + caché KV a 8192 tokens) × 1,1 + 0,5 GB (models/defaults.py); estimación, no medida",
            "equipo": "la gama más alta cuyo modelo mediano (vigente) necesita ≤ 90 % de la memoria para modelos del equipo",
            "labels": ETIQUETAS}


def por_gama(catalog: list[dict] | None = None) -> dict[str, list[str]]:
    """Modelos VIGENTES de cada gama (orden por memoria), p. ej. para la lista de `ollama pull`."""
    if catalog is None:
        from app.models.catalog import CATALOG as catalog
    out: dict[str, list[str]] = {g: [] for g in GAMAS}
    for m in sorted(vigentes(catalog), key=memoria_8k):
        out[gama_de(m)].append(m["name"])
    return out
