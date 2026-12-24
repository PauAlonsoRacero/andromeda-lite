"""NEW-34 — memoria portable v2: el export conserva tipo, ámbito, procedencia, vigencia y estado; el import consulta las
marcas de borrado (tombstones) y entra como propuesta revisable, nunca como confirmado."""
import asyncio

import pytest

from app.memory import blocks as mb
from app.memory import portable as P
from app.memory import store as S


def run(c):
    return asyncio.run(c)


def _nuevo(tmp_path, nombre):
    return S.SemanticMemoryStore(db_path=str(tmp_path / nombre), ollama_url="http://127.0.0.1:1")


@pytest.fixture
def origen(tmp_path):
    s = _nuevo(tmp_path, "a.db")
    yield s
    s.close()


@pytest.fixture
def destino(tmp_path):
    s = _nuevo(tmp_path, "b.db")
    yield s
    s.close()


def _poblar(s):
    d = run(s.add_fact("Vivo en Badalona", event_date="2019-05-01"))
    i = run(s.add_fact("Prefiere respuestas breves", origin="ai", category="preference", expires_at="2099-01-01T00:00:00Z"))
    c = run(s.add_fact("Usa Neovim", origin="ai"))
    mb.confirm_block(s, c)
    p = run(s.add_fact("El cliente paga a 60 días", origin="web", source_ref="doc:contrato", scope="project:acme"))
    return d, i, c, p


def test_export_conserva_tipo_ambito_procedencia_vigencia_y_estado(origen):
    _poblar(origen)
    md = P.export_store_md(origen)
    assert "andromeda_memory: 2" in md
    for frag in ("- belief: declared", "- belief: inferred", "- belief: confirmed", "- scope: project:acme",
                 "- origin: web", "- source_ref: doc:contrato", "- event_date: 2019-05-01", "- expires: 2099-01-01",
                 "- recorded: ", "- kind: "):
        assert frag in md, frag
    parsed = P.parse_any(md)
    por_texto = {e["text"]: e for e in parsed["entries"]}
    assert por_texto["Usa Neovim"]["belief"] == "confirmed" and por_texto["Usa Neovim"]["origin"] == "ai"
    assert por_texto["El cliente paga a 60 días"]["scope"] == "project:acme"


def test_vista_previa_antes_de_exportar(origen):
    _poblar(origen)
    pv = P.export_preview(origen)
    assert pv["entries"] == 4 and pv["by_belief"] == {"confirmed": 1, "declared": 1, "inferred": 2}   # lo de la web es inferido
    assert pv["by_scope"]["project:acme"] == 1


def test_importar_nunca_promueve_a_confirmado(origen, destino):
    _poblar(origen)
    parsed = P.parse_any(P.export_store_md(origen))
    res = run(P.apply_store(destino, parsed, {e["id"] for e in parsed["entries"]}))
    assert len(res["written"]) == 4
    bl = mb.list_blocks(destino, scope="project:acme")
    assert {b.belief for b in bl} == {"inferred"} and all(b.origin == "imported" for b in bl)
    assert not any(b.confirmed for b in bl)
    acme = next(b for b in bl if "60 días" in b.value)
    assert acme.scope == "project:acme"                                         # el ámbito se conserva
    assert mb.stats(destino)["por_estado"]["confirmed"] == 0


def test_solo_entra_lo_aprobado(origen, destino):
    _poblar(origen)
    parsed = P.parse_any(P.export_store_md(origen))
    uno = parsed["entries"][0]["id"]
    assert run(P.apply_store(destino, parsed, {uno}))["written"] == [uno]


def test_dato_borrado_no_reaparece_al_importar_copia_antigua(origen):
    d, *_ = _poblar(origen)
    copia = P.export_store_md(origen)                                            # copia antigua, antes del borrado
    run(origen.delete(d))
    parsed = P.parse_any(copia)
    estados = {e["text"]: e["status"] for e in P.diff_store(origen, parsed)}
    assert estados["Vivo en Badalona"] == "tombstoned"
    run(P.apply_store(origen, parsed, {e["id"] for e in parsed["entries"]}))
    assert not any("Badalona" in b.value for b in mb.list_blocks(origen))


def test_tombstones_del_archivo_se_respetan_en_otra_instalacion(origen, destino):
    d, *_ = _poblar(origen)
    run(origen.delete(d))
    md = P.export_store_md(origen)
    assert "## tombstones" in md and "Badalona" not in md                       # huellas, nunca contenido
    viejo = "\n".join(["---", "andromeda_memory: 2", "exported: 2026-01-01", "entries: 1", "---", "", "## x1",
                       "- kind: reference", "- scope: global", "- origin: user", "- belief: declared", "",
                       "Vivo en Badalona", "", md[md.index("## tombstones"):]])
    parsed = P.parse_any(viejo)
    assert P.diff_store(destino, parsed)[0]["status"] == "tombstoned"


def test_rechazado_no_se_importa(origen, destino):
    _, i, *_ = _poblar(origen)
    copia = P.parse_any(P.export_store_md(origen))
    origen.reject(i)
    estados = {e["text"]: e["status"] for e in P.diff_store(origen, copia)}
    assert estados["Prefiere respuestas breves"] == "tombstoned"


def test_duplicados_y_contradicciones_se_senalan(origen, destino):
    run(destino.add_fact("Vivo en Badalona"))
    _poblar(origen)
    estados = {e["text"]: e["status"] for e in P.diff_store(destino, P.parse_any(P.export_store_md(origen)))}
    assert estados["Vivo en Badalona"] == "same" and estados["Usa Neovim"] == "new"


def test_archivo_invalido_se_rechaza():
    with pytest.raises(P.PortableError):
        P.parse_any("---\nandromeda_memory: 2\n---\n\n## ../x\n- kind: reference\n\nhola")
    with pytest.raises(P.PortableError):
        P.parse_any("---\nandromeda_memory: 2\n---\n\n## a1\n- scope: proyecto raro\n\nhola mundo")
    with pytest.raises(P.PortableError):
        P.parse_any("---\nandromeda_memory: 2\n---\n\n## tombstones\n- no-es-un-hash\n")


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def test_http_export_import_v2(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        st = c.app.state.memory_store
        mid = run(st.add_fact("Usa Fish como shell", origin="ai"))
        mb.confirm_block(st, mid)
        pv = c.get("/api/memory/export-v2/preview").json()
        assert pv["entries"] >= 1 and pv["by_belief"].get("confirmed") == 1
        md = c.get("/api/memory/export-v2").text
        assert "- belief: confirmed" in md
        run(st.delete(mid))
        r = c.post("/api/memory/import-v2/preview", json={"text": md}).json()
        assert {e["status"] for e in r["entries"] if "Fish" in e["text"]} == {"tombstoned"}
        ok = c.post("/api/memory/import-v2/apply", json={"text": md, "approve": [e["id"] for e in r["entries"]]}).json()
        assert ok["written"] == [] or all("Fish" not in x for x in ok["written"])
        assert not any("Fish" in b["value"] for b in c.get("/api/memory/blocks").json()["blocks"])
        assert c.post("/api/memory/import-v2/preview", json={"text": "hola"}).status_code == 400
