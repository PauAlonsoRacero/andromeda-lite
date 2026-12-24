"""Biblioteca podada (5-dic-2026): 4-5 LLM por tier, 7-8 embeddings, todo coherente con el harness (herramientas, prefijos, licencias)."""
import collections

from app.core import model_catalog as mc
from app.memory import embedding_catalog as ec
from app.memory import embeddings as emb


def _llm():
    return [m for m in mc.CATALOG if "embedding" not in m.get("tags", [])]


def _emb():
    return [m for m in mc.CATALOG if "embedding" in m.get("tags", [])]


def test_entre_5_y_6_llm_por_tier():
    # 15-dic: revisión de la biblioteca (test_biblioteca_15dic.py): 5-6 por tier, elegidos por calidad publicada y utilidad.
    por_tier = collections.Counter(mc.enrich_model(m)["tier"] for m in _llm())
    assert set(por_tier) == {1, 2, 3, 4}
    assert all(5 <= n <= 6 for n in por_tier.values()), por_tier


def test_entre_7_y_8_embeddings_y_las_dos_listas_coinciden():
    assert 7 <= len(_emb()) <= 8
    assert 7 <= len(ec.CATALOG) <= 8
    base = lambda n: n.split(":")[0]
    assert {base(m["name"]) for m in _emb()} == {base(c["id"]) for c in ec.CATALOG}


def test_todo_embedding_tiene_ficha_de_prefijos_y_hay_un_solo_recomendado():
    for c in ec.CATALOG:
        assert emb.spec_for(c["id"]).name == emb.base_name(c["id"]), c["id"]       # no cae en «desconocido sin prefijos»
    assert sum(1 for c in ec.CATALOG if c["recommended"]) == 1


def test_todo_llm_declara_herramientas_o_es_especialista_documentado():
    sin = [m["name"] for m in _llm() if not mc.supports_tools(m["name"])]
    assert sin == [], sin                       # el harness es agéntico: nada en la biblioteca que no sepa llamar herramientas


def test_ningun_modelo_de_decision_ni_solo_mac_en_la_biblioteca():
    assert not [m["name"] for m in mc.CATALOG if "decision" in m.get("tags", [])]
    # 15-dic: inkling-2-mini ya tiene etiqueta GGUF (26b-a5b-iq4_NL) además de NVFP4/MLX: deja de ser «solo Mac» y entra.
    assert not [m["name"] for m in mc.CATALOG if m["name"].startswith(("molmo", "medgemma"))]


def test_los_defaults_del_yaml_existen_en_la_biblioteca():
    import yaml
    from pathlib import Path
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "models_default.yaml").read_text(encoding="utf-8"))
    nombres = {m["name"] for m in mc.CATALOG}
    assert cfg["embeddings"]["model"] in nombres
    for r in cfg["rows"]:
        assert r["model"] in nombres, r["model"]


def test_toda_familia_de_la_biblioteca_tiene_perfil_de_llamada():
    from app.agent import family_profile as fp
    sin = [m["name"] for m in _llm() if fp.perfil(m["name"]) is None]
    assert sin == [], sin


def test_toda_familia_de_la_biblioteca_declara_modo_de_herramientas_coherente():
    from app.agent import family_profile as fp
    for m in _llm():
        f = fp.perfil(m["name"])
        assert f["formato"] in ("native", "structured") and f["estado"] == "hipotesis" and f["medido"] is None, m["name"]


def test_cada_llm_de_la_biblioteca_declara_su_apartado():
    from app.core.model_catalog import CATALOG
    llm = [m for m in CATALOG if "embedding" not in m.get("tags", []) and not m["name"].startswith(("qwen3-embedding", "bge", "snowflake", "granite-embedding", "nomic"))]
    sin = [m["name"] for m in llm if not m.get("best_for")]
    assert not sin, sin
