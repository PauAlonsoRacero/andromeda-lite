"""CODE-07: rewind a un punto (código), con punto previo siempre, conflictos y rehacer."""
import hashlib

import pytest
from fastapi.testclient import TestClient

from app.core.version_store import VersionError, VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    s = VersionStore(root, tmp_path / "store")
    yield s
    s.close()


def snap(st):
    return {p.relative_to(st.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(st.root.rglob("*")) if p.is_file() and not p.name.startswith(".andromeda-tmp-")}


def _tres_turnos(st):
    (st.root / "a.txt").write_text("a0")
    (st.root / "b.txt").write_text("b0")
    inicio = snap(st)
    c1 = st.begin("c", "t1", "uno"); st.write(c1, "a.txt", b"a1"); st.write(c1, "n1.txt", b"n1")
    c2 = st.begin("c", "t2", "dos"); st.write(c2, "a.txt", b"a2"); st.delete(c2, "b.txt")
    c3 = st.begin("c", "t3", "tres"); st.write(c3, "n3.txt", b"n3"); st.move(c3, "n1.txt", "n1-renombrado.txt")
    return inicio, c1, c2, c3


def test_volver_al_inicio_de_un_punto_deshace_ese_y_los_posteriores(st):
    inicio, c1, c2, c3 = _tres_turnos(st)
    estado_tras_c1 = {"a.txt": hashlib.sha256(b"a1").hexdigest(), "b.txt": hashlib.sha256(b"b0").hexdigest(), "n1.txt": hashlib.sha256(b"n1").hexdigest()}
    r = st.rewind(c2)                                                          # volver a como estaba justo antes del turno 2
    assert r["conflicts"] == [] and snap(st) == estado_tras_c1
    r = st.rewind(c1, force=False)                                             # y más atrás: al inicio
    assert snap(st) == inicio


def test_siempre_crea_un_punto_previo_fijado_y_rehacer_lo_recupera(st):
    inicio, c1, c2, c3 = _tres_turnos(st)
    final = snap(st)
    r = st.rewind(c1)
    assert snap(st) == inicio and r["pre_cp"] is not None
    pre = next(c for c in st.checkpoints() if c["id"] == r["pre_cp"])
    assert pre["pinned"] == 1 and "volver" in pre["label"].lower()             # fijado: gc no lo borra
    st.restore(r["pre_cp"])                                                    # REHACER: deshace el rewind
    assert snap(st) == final


def test_conflicto_si_se_edito_despues_y_force_no_pierde_lo_del_usuario(st):
    inicio, c1, c2, c3 = _tres_turnos(st)
    (st.root / "a.txt").write_text("a mano")
    r = st.rewind(c1)
    assert r["conflicts"] == ["a.txt"] and r["restored"] == [] and r["pre_cp"] is None
    assert (st.root / "a.txt").read_text() == "a mano"                         # no se tocó nada
    r = st.rewind(c1, force=True)
    assert (st.root / "a.txt").read_text() == "a0"
    st.restore(r["pre_cp"])
    assert (st.root / "a.txt").read_text() == "a mano"                         # la versión del usuario se recupera


def test_plan_en_seco_no_cambia_nada(st):
    inicio, c1, c2, c3 = _tres_turnos(st)
    antes = snap(st)
    p = st.rewind_plan(c2)
    assert snap(st) == antes
    por_ruta = {f["path"]: f["action"] for f in p["files"]}
    assert por_ruta["b.txt"] == "restore" and por_ruta["a.txt"] == "restore" and por_ruta["n3.txt"] == "delete"
    assert p["conflicts"] == []


def test_solo_la_misma_conversacion_y_los_deshacer(st):
    (st.root / "a.txt").write_text("a0")
    c1 = st.begin("convA", "t1"); st.write(c1, "a.txt", b"a1")
    c2 = st.begin("convB", "t1"); st.write(c2, "otra.txt", b"b")              # otra conversación: no se toca
    st.rewind(c1)
    assert (st.root / "a.txt").read_text() == "a0" and (st.root / "otra.txt").read_text() == "b"


def test_punto_inexistente_o_sin_cambios(st):
    with pytest.raises(VersionError):
        st.rewind(999)
    c = st.begin("c", "t")
    with pytest.raises(VersionError):
        st.rewind(c)                                                           # nada que deshacer


def test_http_plan_rewind_y_rehacer(tmp_path, monkeypatch):
    proj = tmp_path / "proy"
    proj.mkdir()
    (proj / "a.txt").write_text("uno")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        fid = c.post("/api/code/folders", headers=h, json={"path": str(proj)}).json()
        fid = fid.get("id") or fid["folder"]["id"]
        from app.routes.code import _store
        s = _store(fid)
        cp = s.begin("c1", "job", "agente")
        s.write(cp, "a.txt", b"dos")
        plan = c.get(f"/api/code/folders/{fid}/rewind/{cp}", headers=h).json()
        assert plan["files"][0]["path"] == "a.txt" and plan["conflicts"] == []
        (proj / "a.txt").write_text("a mano")
        r = c.post(f"/api/code/folders/{fid}/rewind/{cp}", headers=h, json={})
        assert r.status_code == 409 and r.json()["conflicts"] == ["a.txt"]
        r = c.post(f"/api/code/folders/{fid}/rewind/{cp}", headers=h, json={"force": True}).json()
        assert (proj / "a.txt").read_text() == "uno" and r["pre_cp"]
        assert c.post(f"/api/code/folders/{fid}/checkpoints/{r['pre_cp']}/restore", headers=h, json={}).status_code == 200
        assert (proj / "a.txt").read_text() == "a mano"
        assert c.post(f"/api/code/folders/{fid}/rewind/9999", headers=h, json={}).status_code == 400
