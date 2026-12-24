"""CC-25: inventario y purga de datos locales por proyecto: vista previa con motivo, confirmación, sin tocar otros proyectos; un canario no se recupera."""
import json

import pytest

from app.code.rewind_queue import RewindQueueStore
from app.context import partial_summary as ps
from app.context.compact import SummaryStore
from app.core import local_data as ld
from app.core.version_store import store_for

CANARIO = "CANARIO-7f3a9c-no-debe-sobrevivir"


def _montar(tmp_path, monkeypatch, nombre):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    dd = tmp_path / "datos"
    dd.mkdir(exist_ok=True)
    root = tmp_path / nombre
    root.mkdir()
    s = store_for(root)
    cp = s.begin(f"conv-{nombre}", "t", "agente")
    s.write(cp, "a.txt", CANARIO.encode())
    import asyncio
    ms = [{"role": "user", "content": f"{CANARIO} tarea"}] + [{"role": "assistant", "content": "x" * 50}] * 6
    asyncio.run(ps.summarize_range(ms, mode="from", index=1, chat=None, conv=f"conv-{nombre}", data_dir=dd))
    st = SummaryStore(dd / "summaries.db")
    st.put(f"conv-{nombre}", 3, "cadena", f"resumen con {CANARIO}")
    RewindQueueStore(dd).put(f"conv-{nombre}", {"cp": 1, "pre_cp": None, "fid": "f", "chat": True,
                                                "messages": [{"role": "user", "content": CANARIO, "id": "m1"}], "anchor": {"count": 1, "last_id": "m1"}})
    return dd, root


def _canario_en_disco(dd, conv=None):
    hallado = []
    for f in dd.rglob("*"):
        if f.is_file():
            try:
                if CANARIO.encode() in f.read_bytes() and (conv is None or conv in f.read_bytes().decode("latin-1")):
                    hallado.append(f.relative_to(dd).as_posix())
            except OSError:
                pass
    return hallado


def test_inventario_con_motivo_y_purga_con_confirmacion(tmp_path, monkeypatch):
    dd, root = _montar(tmp_path, monkeypatch, "a")
    p = ld.plan(dd, root, ["conv-a"])
    ids = {i["kind"] for i in p["items"]}
    assert ids == {"versions", "context_archive", "summaries", "rewind_queue"} and all(i["reason"] for i in p["items"]) and p["total_bytes"] > 0
    assert CANARIO not in json.dumps(p)                                                   # el informe no lleva contenido
    assert _canario_en_disco(dd)                                                           # antes de purgar, el canario está en disco
    with pytest.raises(ld.LocalDataError):
        ld.purge(dd, root, ["conv-a"], "huella-falsa")
    r = ld.purge(dd, root, ["conv-a"], p["confirm"])
    assert set(r["purged"]) == ids and r["after"] == []
    assert _canario_en_disco(dd) == []                                                     # tras purgar, no se recupera de la carpeta de datos
    assert ld.purge(dd, root, ["conv-a"], ld.plan(dd, root, ["conv-a"])["confirm"])["purged"] == {}       # idempotente


def test_la_purga_no_toca_otro_proyecto_ni_fuera_de_la_carpeta(tmp_path, monkeypatch):
    dd, a = _montar(tmp_path, monkeypatch, "a")
    _, b = _montar(tmp_path, monkeypatch, "b")
    ajeno = tmp_path / "ajeno.txt"; ajeno.write_text(CANARIO)
    (a / "a.txt").write_text("archivo del proyecto")
    p = ld.plan(dd, a, ["conv-a"])
    ld.purge(dd, a, ["conv-a"], p["confirm"])
    assert (a / "a.txt").read_text() == "archivo del proyecto" and ajeno.read_text() == CANARIO         # ni el proyecto ni nada ajeno
    assert {i["kind"] for i in ld.inventory(dd, b, ["conv-b"])["items"]} == {"versions", "context_archive", "summaries", "rewind_queue"}
    assert store_for(b).checkpoints()                                                                 # el historial del otro proyecto sigue vivo
    assert [f for f in _canario_en_disco(dd) if "conv-a" in f] == []


def test_categorias_y_vista_previa_sin_efectos(tmp_path, monkeypatch):
    dd, root = _montar(tmp_path, monkeypatch, "a")
    antes = _canario_en_disco(dd)
    p = ld.plan(dd, root, ["conv-a"], kinds=["context_archive"])
    assert [i["kind"] for i in p["items"]] == ["context_archive"] and _canario_en_disco(dd) == antes          # plan no borra
    with pytest.raises(ld.LocalDataError):
        ld.plan(dd, root, [], kinds=["todo"])
    ld.purge(dd, root, ["conv-a"], p["confirm"], kinds=["context_archive"])
    assert {i["kind"] for i in ld.inventory(dd, root, ["conv-a"])["items"]} == {"versions", "summaries", "rewind_queue"}


def test_modo_sin_escritura_de_transcripciones_y_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0")); (tmp_path / "ws0").mkdir()
    proy = tmp_path / "proy"; proy.mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        j = c.post("/api/code/folders", headers=h, json={"path": str(proy)}).json()
        fid = j.get("id") or j["folder"]["id"]
        msgs = [{"role": "user", "content": "a" * 80}] * 8
        assert c.put("/api/cc/local-data/settings", headers=h, json={"write_transcripts": False}).json() == {"write_transcripts": False}
        r = c.post("/api/cc/context/summarize-range", headers=h, json={"messages": msgs, "mode": "from", "index": 2, "conv_id": "k"}).json()
        assert r["archive_id"] is None and not (tmp_path / "datos" / "context_archive").exists()          # nada escrito
        c.put("/api/cc/local-data/settings", headers=h, json={"write_transcripts": True})
        r = c.post("/api/cc/context/summarize-range", headers=h, json={"messages": msgs, "mode": "from", "index": 2, "conv_id": "k"}).json()
        assert r["archive_id"]
        pl = c.post("/api/cc/local-data/plan", headers=h, json={"folder_id": fid, "convs": ["k"]}).json()
        assert [i["kind"] for i in pl["items"]] == ["context_archive"]
        assert c.post("/api/cc/local-data/purge", headers=h, json={"folder_id": fid, "convs": ["k"], "confirm": "x"}).status_code == 409
        assert c.post("/api/cc/local-data/purge", headers=h, json={"folder_id": fid, "convs": ["k"], "confirm": pl["confirm"]}).json()["after"] == []
        assert c.put("/api/cc/local-data/settings", headers=h, json={"write_transcripts": "no"}).status_code == 400
