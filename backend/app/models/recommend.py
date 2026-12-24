"""MOD-02 — recomendaciones de modelos por hardware y capacidades, calculadas desde el catálogo (core/model_catalog.py)
y la memoria MEDIDA del equipo. Nada de listas fijas: Start y Ajustes consumen `GET /api/models/recommend`.

Categorías: chat (general), tools (sabe llamar herramientas: lo necesita el agente), vision (entiende imágenes) y
embeddings (memoria semántica y documentos). Nunca se recomienda un modelo que no cabe (`fits_status == "no_apto"`).
Cada recomendación lleva razones como códigos con parámetros (la interfaz las traduce) y sus requisitos.
CATALOGO-GAMAS-01DIC (core/model_gamas.py): cada modelo lleva su gama (bajo/medio/alto/extremo) y su estado (medido/sin medir);
la respuesta dice la gama del equipo (`gama`) y los mejores por gama (`por_gama`). Los modelos de LEGADO (generación antigua con
sucesor) no se recomiendan nunca; siguen funcionando si están instalados.
"""
from __future__ import annotations

from app.models import gamas as G
from app.models.catalog import CATALOG, enrich_model

CATEGORIES = ("chat", "tools", "vision", "embeddings")
PER_CATEGORY = 3


def _en(m: dict, cat: str) -> bool:
    tags = set(m.get("tags") or [])
    if cat == "embeddings":
        return "embedding" in tags
    if "embedding" in tags:
        return False
    if cat == "vision":
        return "vision" in tags
    if cat == "tools":
        return bool(m.get("supports_tools")) and bool(tags & {"general", "reasoning"})
    return bool(tags & {"general", "reasoning"})        # los solo-de-código no se recomiendan para conversar


def _puntos(m: dict, cat: str) -> tuple:
    """Orden: holgado antes que justo; verificado; luego el más capaz que cabe (por tramos de 8B, para que un modelo
    antiguo algo mayor no gane a uno reciente), después el más reciente y, a igualdad, el más ligero."""
    holgura = 1 if m.get("fits_status") == "apto" else 0
    # 1-dic: un modelo «sin medir» nunca pasa por delante de uno MEDIDO (perfiles-modelos.json; core/model_gamas.estado)
    medido = 1 if G.estado(m["name"]) == "medido" else 0
    if cat == "embeddings":                                   # mismo orden que usa la memoria (embeddings.PRIORITY)
        from app.memory.embeddings import PRIORITY
        nombres = [p.name for p in PRIORITY]
        base = str(m.get("name") or "").split(":")[0]
        prio = -nombres.index(base) if base in nombres else -len(nombres)
        return (holgura, medido, 1 if m.get("verified", True) else 0, prio, -float(m.get("vram_estimated_gb") or 0))
    tramo = int(float(m.get("params_b") or 0) // 8)
    return (holgura, medido, 1 if m.get("verified", True) else 0, tramo, str(m.get("added") or ""), -float(m.get("vram_estimated_gb") or 0))


def _razones(m: dict, cat: str, memoria: float, instalados: set[str]) -> list[dict]:
    r = [{"code": "fits_comfortably" if m["fits_status"] == "apto" else "fits_tight",
          "params": {"need_gb": m["vram_estimated_gb"], "have_gb": memoria}}]
    if cat == "tools":
        r.append({"code": "supports_tools", "params": {}})
    if cat == "vision":
        r.append({"code": "sees_images", "params": {}})
    if cat == "embeddings":
        r.append({"code": "for_memory_and_docs", "params": {}})
    if m.get("est_tokens_per_sec"):
        r.append({"code": "speed", "params": {"tps": m["est_tokens_per_sec"]}})
    if m.get("context"):
        r.append({"code": "context", "params": {"tokens": m["context"]}})
    if m["name"] in instalados:
        r.append({"code": "installed", "params": {}})
    if not m.get("verified", True):
        r.append({"code": "unverified_tag", "params": {}})
    return r


def recommend(memory_gb: float, *, source: str = "ram", bandwidth: float = 0, installed: set[str] | None = None,
              catalog: list[dict] | None = None) -> dict:
    instalados = set(installed or ())
    catalog = catalog or CATALOG
    # enrich_model descuenta 1,5 GB de colchón del total que recibe
    enriquecidos = [enrich_model(m, user_bandwidth=bandwidth, user_vram=float(memory_gb)) for m in catalog]
    caben = [m for m in enriquecidos if m.get("fits_status") in ("apto", "apto_justo") and not G.es_legado(m["name"])]
    from app.platform_support import footprint as _fp                     # NEW-49: perfil mínimo → solo modelos pequeños
    try:
        minimo = not _fp.allows("model_size")
    except Exception:                                         # noqa: BLE001
        minimo = False
    if minimo:
        caben = [m for m in caben if _fp.model_ok(m.get("size_gb") or round(float(m.get("params_b") or 0) * 0.65, 1))]
    out = {"memory_gb": round(float(memory_gb), 1), "source": source, "categories": {}, "footprint": "minimal" if minimo else "full",
           "gama": G.gama_equipo(memory_gb, catalog), "gamas": G.criterios()}

    def fila(m: dict, cat: str) -> dict:
        a = G.anotar(m, catalog)
        return {"name": m["name"], "family": m.get("family"), "params_b": m.get("params_b"),
                "size_gb": m.get("size_gb") or round(float(m.get("params_b") or 0) * 0.65, 1),
                "fits": m["fits_status"], "installed": m["name"] in instalados,
                "requirements": {"memory_gb": m["vram_estimated_gb"], "context": m.get("context")},
                "reasons": _razones(m, cat, round(float(memory_gb), 1), instalados),
                **{k: a[k] for k in ("gama", "gama_label", "memoria_8k_gb", "estado", "estado_label") if k in a},
                **({"hipotesis_familia": a["hipotesis_familia"]} if "hipotesis_familia" in a else {})}
    for cat in CATEGORIES:
        lista = sorted((m for m in caben if _en(m, cat)), key=lambda m: _puntos(m, cat), reverse=True)[:PER_CATEGORY]
        out["categories"][cat] = [fila(m, cat) for m in lista]
    por: dict[str, list[str]] = {}
    for m in sorted((m for m in caben if _en(m, "chat")), key=lambda m: _puntos(m, "chat"), reverse=True):
        g = G.gama_de(m)
        if len(por.setdefault(g, [])) < PER_CATEGORY:
            por[g].append(m["name"])
    out["por_gama"] = {g: por[g] for g in G.GAMAS if g in por}
    out["none_fit"] = not caben
    return out
