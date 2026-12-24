"""MOD-02 — recomendaciones razonadas por hardware: perfiles distintos dan recomendaciones distintas; nunca uno que no
cabe; categorías de visión, herramientas y embeddings; sin listas fijas en la interfaz."""
from pathlib import Path

from app.core.model_recommend import CATEGORIES, recommend

ROOT = Path(__file__).resolve().parents[1]


def test_perfiles_distintos_recomendaciones_distintas_y_razonadas():
    peq, med, gra = recommend(6), recommend(16), recommend(48)
    assert [x["name"] for x in peq["categories"]["chat"]] != [x["name"] for x in gra["categories"]["chat"]]
    assert max(x["params_b"] for x in gra["categories"]["chat"]) > max(x["params_b"] for x in peq["categories"]["chat"])
    for r in (peq, med, gra):
        for cat in CATEGORIES:
            for x in r["categories"][cat]:
                assert x["reasons"] and x["reasons"][0]["code"] in ("fits_comfortably", "fits_tight")
                assert x["requirements"]["memory_gb"] <= r["memory_gb"] - 1.5 + 1e-9    # nunca algo que no cabe


def test_categorias_y_capacidades():
    r = recommend(32)
    assert set(r["categories"]) == {"chat", "tools", "vision", "embeddings"}
    assert all(any(z["code"] == "supports_tools" for z in x["reasons"]) for x in r["categories"]["tools"])
    assert all(any(z["code"] == "sees_images" for z in x["reasons"]) for x in r["categories"]["vision"])
    assert r["categories"]["embeddings"] and all(any(z["code"] == "for_memory_and_docs" for z in x["reasons"]) for x in r["categories"]["embeddings"])


def test_equipo_muy_pequeno_no_recomienda_nada_que_no_cabe():
    r = recommend(2)
    assert all(x["requirements"]["memory_gb"] <= 0.5 for c in r["categories"].values() for x in c)
    assert r["none_fit"] in (True, False)


def test_marca_instalados():
    r = recommend(16)
    nombre = r["categories"]["chat"][0]["name"]
    r2 = recommend(16, installed={nombre})
    assert r2["categories"]["chat"][0]["installed"] is True
    assert any(z["code"] == "installed" for z in r2["categories"]["chat"][0]["reasons"])


def test_ruta(shared_client):
    r = shared_client.get("/api/models/recommend")
    assert r.status_code == 200 and set(r.json()["categories"]) == {"chat", "tools", "vision", "embeddings"}


def test_sin_listas_fijas_en_la_interfaz():
    for f in ("Start.jsx", "Onboarding.jsx"):
        p = ROOT / "frontend/src/components" / f
        if p.exists():
            assert "STARTER_MODELS" not in p.read_text(encoding="utf-8"), f
