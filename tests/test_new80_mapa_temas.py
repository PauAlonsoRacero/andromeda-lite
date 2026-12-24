"""NEW-80 — mapa de temas opcional sobre el índice existente: determinista, incremental y cacheado en memoria, sin cruzar proyectos,
lo borrado desaparece, de la memoria nunca sale el texto y la utilidad se mide en el banco P40 (dominio abierto)."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.core import topic_map as tm

RAIZ = Path(__file__).resolve().parents[1]
COCINA = ["Receta de paella con arroz bomba y azafrán", "El arroz de la paella se cuece veinte minutos con azafrán",
          "Sofrito de tomate para la paella de marisco", "Arroz negro con tinta de calamar y sofrito"]
REDES = ["Configurar la VLAN del switch Cisco en el puerto troncal", "El switch Cisco usa VLAN nativa en el troncal",
         "Subred /24 para la VLAN de servidores del switch", "Router y switch Cisco con enrutamiento entre VLAN"]


def _items(textos, pref="mem"):
    return [tm.make_item(f"{pref}:{i:02d}", "memoria", f"{i:02d}", "memoria · general", t) for i, t in enumerate(textos)]


@pytest.fixture(autouse=True)
def _limpia():
    tm.clear_cache()
    yield
    tm.clear_cache()


def _grupos(res):
    return sorted(sorted(m["ref"] for m in t["members"]) for t in res["topics"])


def test_determinista_y_separa_temas_distintos():
    a = tm.build("s", _items(COCINA + REDES))
    tm.clear_cache()
    b = tm.build("s", list(reversed(_items(COCINA + REDES))))
    assert tm.public(a) | {"generated_at": 0, "recalculo": ""} == tm.public(b) | {"generated_at": 0, "recalculo": ""}
    assert a["method"] == "terminos" and _grupos(a) == [["00", "01", "02", "03"], ["04", "05", "06", "07"]]
    etiquetas = {w for t in a["topics"] for w in t["terms"]}
    assert {"paella", "switch"} <= etiquetas or {"arroz", "vlan"} <= etiquetas


def test_cache_incremental_borrado_y_completo():
    base = _items(COCINA + REDES + ["Paella valenciana con arroz y azafrán del mercado", "VLAN de invitados en el switch Cisco"])
    assert tm.build("s", base)["recalculo"] == "completo"
    assert tm.build("s", base)["recalculo"] == "cache"
    nuevo = base + [tm.make_item("mem:99", "memoria", "99", "memoria · general", "Arroz con azafrán y sofrito para paella")]
    r = tm.build("s", nuevo)
    assert r["recalculo"] == "incremental"
    t99 = next(t for t in r["topics"] if "99" in [m["ref"] for m in t["members"]])
    assert "00" in [m["ref"] for m in t99["members"]]                 # el nuevo cae con la cocina
    sin = [it for it in nuevo if it.key != "mem:00"]                   # borrado → desaparece
    r2 = tm.build("s", sin)
    assert "00" not in [m["ref"] for t in r2["topics"] for m in t["members"]] and r2["items"] == len(sin)
    assert tm.build("s", _items(REDES))["recalculo"] == "completo"    # cambio grande: entero


def test_embeddings_guardados_si_todos_tienen_vector_del_mismo_esquema():
    its = _items(COCINA + REDES)
    for i, it in enumerate(its):
        it.vec, it.scheme = ([1.0, 0.1 * (i % 2), 0.0] if i < 4 else [0.0, 0.1 * (i % 2), 1.0]), "m|3|x"
    r = tm.build("v", its)
    assert r["method"] == "embeddings" and _grupos(r) == [["00", "01", "02", "03"], ["04", "05", "06", "07"]]
    its[0].scheme = "otro|3|x"                                          # esquemas mezclados: no se comparan vectores
    assert tm.build("v2", its)["method"] == "terminos"


def _store(tmp_path):
    from app.memory import store as S
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def batch(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = batch
    return s


def test_no_cruza_proyectos_y_no_devuelve_el_texto_de_la_memoria(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.core import projects
    projects.save_file("proyecto1", "notas/red.md", "# Red\nLa VLAN del switch Cisco va por el troncal.\n\n# Cocina\nPaella con azafrán.\n".encode())
    projects.save_file("proyecto2", "secreto.md", b"# Proyecto ajeno\nContrato confidencial con Zeta.\n")
    s = _store(tmp_path)
    try:
        async def carga():
            await s.add_fact("Mi switch Cisco de casa tiene la VLAN 20 para invitados", scope="project:proyecto1", decide=False)
            await s.add_fact("El proyecto Zeta factura cuatro millones", scope="project:proyecto2", decide=False)
            await s.add_fact("Me gusta la paella valenciana de mi abuela", scope="global", decide=False)
        asyncio.run(carga())
        r = tm.public(tm.for_scope(store=s, project_id="proyecto1"))
        txt = json.dumps(r, ensure_ascii=False)
        assert "secreto.md" not in txt and "Zeta" not in txt and "abuela" not in txt
        assert "notas/red.md" in txt and r["items"] == 3
        assert "Mi switch Cisco de casa tiene la VLAN 20" not in txt            # de la memoria: id y categoría, nunca el texto
        g = json.dumps(tm.public(tm.for_scope(store=s, project_id=None)), ensure_ascii=False)
        assert "red.md" not in g and "Zeta" not in g and '"memoria"' in g
        projects.delete_path("proyecto1", "notas/red.md")                             # borrado del índice → fuera del mapa
        assert "notas/red.md" not in json.dumps(tm.public(tm.for_scope(store=s, project_id="proyecto1")))
    finally:
        s.close()


def test_ruta_http_opcional_y_solo_lectura(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/topic-map")
        assert r.status_code == 200 and r.json()["enabled"] is False            # apagado de serie
        ui = Path(c.app.state.settings.memory_db_path).parent / "ui_state.json"
        ui.write_text(json.dumps({"andromeda_topic_map": True}))
        r = c.get("/api/topic-map")
        assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["scope"] == "global"
        assert c.get("/api/topic-map", params={"project": "../x"}).status_code == 400
        assert c.get("/api/topic-map", params={"project": "proyecto9"}).json()["scope"] == "project:proyecto9"
        assert c.post("/api/topic-map").status_code == 405


def test_banco_dominio_abierto_mide_si_el_mapa_ayuda():
    sys.path.insert(0, str(RAIZ))
    from eval import topic_map_eval as te
    rep = asyncio.run(te.run(limite=4))
    assert rep["casos"] == 4 and set(rep["por_k"]) == {"k=1", "k=8"}
    for v in rep["por_k"].values():
        assert set(v["resultados"]) == {"busqueda", "busqueda+mapa"} and "delta_exactitud" in v
    assert rep["veredicto"] in ("adoptar por defecto", "no aporta: queda opcional (apagado)")
