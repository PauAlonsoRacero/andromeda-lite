"""Lote CATALOGO-GAMAS-01DIC: gamas de modelo (bajo/medio/alto/extremo) calculadas de los datos, gama del equipo, legado con
sustituto y valores por defecto de la generación nueva. Lo medido no se borra; lo nuevo se recomienda aunque esté «sin medir»."""
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))
from app.core import model_gamas as G  # noqa: E402
from app.core.model_catalog import CATALOG  # noqa: E402
from app.core.model_recommend import recommend  # noqa: E402

POR = {m["name"]: m for m in CATALOG}
# Biblioteca podada (5-dic): los modelos antiguos ya no están en CATALOG; siguen siendo «legado» por su nombre si están instalados.
_PARAMS_LEGADO = {"gemma3:27b": 27, "gemma3:12b": 12, "phi3.5:3.8b": 3.8, "qwen3:8b": 8, "mistral:7b": 7, "devstral:24b": 24,
                  "llama3.1:8b": 8, "llava:7b": 7, "mixtral:8x7b": 47,
                  "ministral-3:14b": 14, "devstral-small-2:24b": 24}


def _legado(n):
    return {"name": n, "family": n.split(":")[0], "params_b": _PARAMS_LEGADO[n], "tags": ["general"], "context": 8192}

IDIOMAS = set(re.findall(r"\{ id: '(\w+)'", (ROOT / "frontend/src/stores/i18n.js").read_text(encoding="utf-8")))


def test_gama_sale_de_la_memoria_a_8k_y_no_se_escribe_a_mano():
    for m in CATALOG:
        assert not ("gama" in m and not m.get("gama_motivo")), m["name"]          # excepción solo anotada
        g, mem = G.gama_de(m), G.memoria_8k(m)
        assert g == G.gama_por_memoria(mem)
        assert mem >= float(m.get("size_gb") or m["params_b"] * 0.65)              # nunca menos que los pesos
    assert [G.gama_por_memoria(x) for x in (8.0, 8.1, 16.0, 16.1, 30.0, 30.1)] == ["bajo", "medio", "medio", "alto", "alto", "extremo"]


@pytest.mark.parametrize("name,gama", [("phi4-mini:3.8b", "bajo"), ("qwen3.5:4b", "bajo"), ("gemma4:12b", "medio"),
                                       ("ornith-1.5:9b", "medio"), ("bonsai-2:27b", "medio"), ("gemma4:31b", "alto"), ("flint:40b", "alto"),
                                       ("qwen3.6:35b-a3b", "alto"), ("nemotron3:33b", "extremo"), ("flint-1.1:40b-a2b", "extremo"),
                                       ("inkling-2-mini:26b-a5b", "alto"), ("qwen4:35b-a3b", "extremo")])
def test_gamas_de_referencia(name, gama):
    assert G.gama_de(POR[name]) == gama


@pytest.mark.parametrize("mem,gama", [(6.5, "bajo"), (8, "bajo"), (12, "medio"), (16, "medio"), (36, "alto"), (48, "extremo")])
def test_gama_del_equipo(mem, gama):
    assert G.gama_equipo(mem)["id"] == gama


def test_mac_48_gb_es_alto_con_la_extrema_sin_margen():
    r = G.gama_equipo(36.0)                               # 75 % de 48 GB: memoria para modelos de /api/models/recommend
    assert r["id"] == "alto" and "extremo" in r["sin_margen"] and "extremo" in r["caben"]


def test_etiquetas_en_los_seis_idiomas_de_la_interfaz():
    assert IDIOMAS == {"es", "en", "ca", "fr", "de", "zh"}
    for tabla in (*G.ETIQUETAS.values(), *G.ESTADOS.values(), G.EQUIPO):
        assert set(tabla) == IDIOMAS and all(tabla.values())


@pytest.mark.parametrize("viejo,nuevo", [("gemma3:27b", "gemma4:31b"), ("gemma3:12b", "gemma4:12b"), ("phi3.5:3.8b", "phi4-mini:3.8b"),
                                         ("qwen3:8b", "qwen3.5:9b")])
def test_legado_con_sucesor_de_la_familia(viejo, nuevo):
    a = G.anotar(_legado(viejo))
    assert a["legado"] and a["estado"] == "legado" and a["sustituto"] == {"name": nuevo, "via": "familia"}


def test_legado_sin_sucesor_tiene_reemplazo_vigente_de_la_misma_gama():
    # 15-dic: mistral/devstral y los retirados (ministral-3, devstral-small-2, laguna-xs.2) ya no tienen sucesor en el catálogo
    for n in ("llama3.1:8b", "llava:7b", "mixtral:8x7b", "mistral:7b", "devstral:24b", "ministral-3:14b", "devstral-small-2:24b"):
        s = G.sustituto(_legado(n), CATALOG)
        assert s and s["via"] == "misma_gama" and not G.es_legado(s["name"]) and G.gama_de(POR[s["name"]]) == G.gama_de(_legado(n))


def test_lo_medido_no_se_borra_y_el_legado_medido_sigue_en_los_perfiles():
    perf = json.loads((ROOT / "config/skills/llm/perfiles-modelos.json").read_text(encoding="utf-8"))["modelos"]
    assert {"gemma3:27b", "phi3.5:3.8b", "gemma4:12b"} <= set(perf)
    assert not {"gemma3:27b", "phi3.5:3.8b"} & set(POR)                            # podados de la biblioteca (5-dic); su perfil medido queda
    assert G.estado("gemma4:12b") == "medido" and G.estado("gemma3:27b") == "legado" and G.estado("gemma4:31b") == "sin medir"


def test_hipotesis_de_familia_rotulada_solo_para_sin_medir():
    h = G.anotar(POR["gemma4:31b"])["hipotesis_familia"]
    assert h["desde"] == "gemma4:12b" and "hipótesis" in h["nota"]
    assert "hipotesis_familia" not in G.anotar(POR["gemma4:12b"])


@pytest.mark.parametrize("mem", [4, 6, 8, 12, 16, 24, 36, 48, 64])
def test_recomendacion_dice_la_gama_y_nunca_recomienda_legado(mem):
    r = recommend(mem)
    assert r["gama"]["id"] in G.GAMAS and set(r["gama"]["phrase"]) == IDIOMAS
    assert r["gamas"]["limites_gb"] == G.LIMITES_GB
    for cat in r["categories"].values():
        for x in cat:
            assert not G.es_legado(x["name"]) and x["gama"] in G.GAMAS and x["estado"] in ("medido", "sin medir")
            assert set(x["gama_label"]) == IDIOMAS
    for g, nombres in r["por_gama"].items():
        assert all(G.gama_de(POR[n]) == g and not G.es_legado(n) for n in nombres)


def test_medidos_por_delante_y_nuevos_sin_medir_recomendados():
    r = recommend(36)
    chat = [x["estado"] for x in r["categories"]["chat"]]
    assert chat == sorted(chat, key=lambda e: e != "medido")
    assert any(x["estado"] == "sin medir" for c in recommend(6)["categories"].values() for x in c)


def test_valores_por_defecto_sin_legado():
    t = yaml.safe_load((ROOT / "config/models_default.yaml").read_text(encoding="utf-8"))
    assert not [r["model"] for r in t["rows"] if G.es_legado(r["model"])]
    from app.memory.embeddings import PRIORITY
    assert t["embeddings"]["model"].split(":")[0] == PRIORITY[0].name
    from app.routes.models import _pack_modelos, power_pack_for
    for mem in (4, 8, 16, 32, 64):
        assert not [n for n in power_pack_for(mem).values() if G.es_legado(n)]
        assert set(power_pack_for(mem).values()) <= set(_pack_modelos())            # tamaños salen del catálogo
    from app.routes.multimodal import VISION_MODELS
    assert VISION_MODELS and not [n for n in VISION_MODELS if G.es_legado(n)]
    from app.memory.llm_extractor import SMALL_MODELS
    assert not G.es_legado(SMALL_MODELS[0])


def test_por_gama_y_listado_de_candidatos_por_gama():
    pg = G.por_gama()
    assert set(pg) == set(G.GAMAS) and all(pg.values())
    from eval import evaluar as E
    txt = E.listar_candidatos([], 64.0, gama="extremo")
    assert "nemotron3:33b" in txt and "qwen3.5:4b" not in txt


def test_ruta_catalogo_lleva_gama_y_estado(shared_client):
    d = shared_client.get("/api/models/catalog").json()
    assert d["gamas"]["limites_gb"] == G.LIMITES_GB
    m = {x["name"]: x for x in d["models"]}
    assert "gemma3:27b" not in m                                                    # biblioteca podada (5-dic)
    assert m["gemma4:31b"]["estado"] == "sin medir" and m["gemma4:31b"]["gama"] == "alto"
