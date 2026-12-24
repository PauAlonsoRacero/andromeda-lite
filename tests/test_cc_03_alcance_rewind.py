"""CC-03: el menú de rebobinar dice qué cubre y marca como no reversible lo que un comando de shell cambió fuera del historial."""
import pytest

from app.core.version_store import VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    s = VersionStore(root, tmp_path / "store")
    yield s
    s.close()


def _shell(st, cp, fn):
    antes = st.shell_snapshot()
    fn()
    return st.note_shell_effects(cp, antes, st.shell_snapshot(), "run_command")


def test_run_command_sobre_archivo_no_editado_antes_es_no_reversible(st):
    (st.root / "viejo.txt").write_text("v0")
    cp = st.begin("c", "t1", "uno")
    st.write(cp, "editado.txt", b"e")
    def comando():
        (st.root / "viejo.txt").write_text("cambiado por shell, más largo")
        (st.root / "nuevo.log").write_text("x")
    noted = _shell(st, cp, comando)
    assert {(n["path"], n["kind"]) for n in noted} == {("viejo.txt", "modified"), ("nuevo.log", "created")}
    plan = st.rewind_plan(cp)
    irr = {(i["path"], i["kind"]) for i in plan["irreversible"]}
    assert irr == {("viejo.txt", "modified"), ("nuevo.log", "created")}
    assert "shell" in plan["coverage"]["not_reversible"] and plan["coverage"]["keep_checkpoints"] == 100
    # «volver» deshace lo registrado y NO lo del shell: la afirmación de la interfaz es cierta
    r = st.rewind(cp)
    assert not (st.root / "editado.txt").exists()
    assert (st.root / "viejo.txt").read_text().startswith("cambiado") and (st.root / "nuevo.log").exists()
    assert {i["path"] for i in r["irreversible"]} == {"viejo.txt", "nuevo.log"}
    assert st.irreversible_counts()[cp] == 2


def test_archivo_ya_editado_en_el_turno_no_se_marca(st):
    (st.root / "a.txt").write_text("a0")
    cp = st.begin("c", "t1", "uno")
    st.write(cp, "a.txt", b"a1")
    noted = _shell(st, cp, lambda: (st.root / "a.txt").write_text("a2 por shell"))
    assert noted == [] and st.rewind_plan(cp)["irreversible"] == []     # rewind lo devuelve a a0: es reversible


def test_borrado_background_y_posteriores_en_alcance(st):
    (st.root / "b.txt").write_text("b")
    c1 = st.begin("c", "t1", "uno"); st.write(c1, "x.txt", b"x")
    c2 = st.begin("c", "t2", "dos")
    _shell(st, c2, lambda: (st.root / "b.txt").unlink())
    st.note_external(c2, "", "background", "run_command")
    kinds = {(i["cp"], i["kind"]) for i in st.rewind_plan(c1)["irreversible"]}
    assert kinds == {(c2, "deleted"), (c2, "background")}
    assert st.rewind_plan(c2)["irreversible"] and not [i for i in st.rewind_plan(c1)["irreversible"] if i["cp"] == c1]


def test_ignora_git_y_node_modules_y_sin_punto_no_hace_nada(st):
    cp = st.begin("c", "t1", "uno")
    def comando():
        (st.root / ".git").mkdir(); (st.root / ".git" / "HEAD").write_text("x")
        (st.root / "node_modules").mkdir(); (st.root / "node_modules" / "m.js").write_text("x")
    assert _shell(st, cp, comando) == []
    assert st.note_shell_effects(None, st.shell_snapshot(), st.shell_snapshot()) == []
    st.note_external(None, "a", "created"); st.note_external(cp, "a", "inventado")
    assert st.irreversible_counts() == {}


def test_tope_de_escaneo_marca_no_escaneado(st, monkeypatch):
    monkeypatch.setattr(VersionStore, "SHELL_MAX_FILES", 2)
    for i in range(5):
        (st.root / f"f{i}.txt").write_text("x")
    cp = st.begin("c", "t1", "uno")
    st.note_shell_effects(cp, st.shell_snapshot(), st.shell_snapshot())
    assert [i["kind"] for i in st.rewind_plan(cp)["irreversible"]] == ["unscanned"]


def test_ruta_checkpoints_y_plan_http_llevan_irreversibles(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    proj = tmp_path / "proy"; proj.mkdir()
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
        cp = s.begin("c1", "job", "agente"); s.note_external(cp, "q.txt", "modified")
        j = c.get(f"/api/code/folders/{fid}/checkpoints", headers=h).json()
        assert j["checkpoints"][0]["irreversible"] == 1 and j["coverage"]["keep_checkpoints"] == 100
        plan = c.get(f"/api/code/folders/{fid}/rewind/{cp}", headers=h).json()
        assert plan["files"] == [] and plan["irreversible"][0]["path"] == "q.txt"


def test_handler_run_command_anota_en_el_punto(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.agent import commands
    root = tmp_path / "w"; root.mkdir(); (root / "k.txt").write_text("k")
    s = VersionStore(root, tmp_path / "store")
    cp = s.begin("c", "t", "agente")
    ws = SimpleNamespace(root=root, versions=s, checkpoint=cp)
    monkeypatch.setattr(commands, "_handler_raw", lambda ctx, a: (root / "k.txt").write_text("cambiado largo") and "ok")
    commands._handler(SimpleNamespace(workspace=ws, extra={}), {"command": "x"})
    assert [(i["path"], i["kind"]) for i in s.rewind_plan(cp)["irreversible"]] == [("k.txt", "modified")]
    assert s.irreversible_counts()[cp] == 1
    s.close()
