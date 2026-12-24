"""Hilos de Andromeda Code (23-dic): cada uno con sus mensajes, archivos fijados, revisión, estado y —si se pide— su worktree."""
from __future__ import annotations

import subprocess
import threading
import time

import pytest

from app.agent import capabilities as caps_mod
from app.agent.loop import ModelReply
from app.control_plane import code_review as R
from app.control_plane import code_threads as T
from app.control_plane import thread_worktree as W
from app.data.thread_data import ThreadData, conv_of


def git(root, *a):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=root, check=True, capture_output=True, text=True).stdout


def repo(root):
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("uno\ndos\ntres\n")
    (root / "b.txt").write_text("b\n")
    (root / ".gitignore").write_text("*.local\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "inicio")
    return root


# ── datos por conversación ───────────────────────────────────────────────────

def test_fijados_hallazgos_y_recibos_no_se_mezclan(tmp_path):
    d = ThreadData(tmp_path / "x.db")
    d.set_pins("thread:a", ["uno.py", "uno.py", " "])
    d.set_pins("thread:b", ["dos.py"])
    R.save_review(d, "thread:a", 1, {"summary": "mal", "verdict": "changes", "findings": [{"severity": "high", "file": "uno.py", "line": 3, "title": "falla", "detail": ""}]})
    d.add_check("thread:b", 2, "pytest", "passed")
    assert d.pins("thread:a") == ["uno.py"] and d.pins("thread:b") == ["dos.py"]
    assert [f["title"] for f in d.findings("thread:a")] == ["falla"] and d.findings("thread:b") == []
    assert [c["state"] for c in d.checks("thread:a")] == ["failed"] and [c["name"] for c in d.checks("thread:b")] == ["pytest"]
    fid = d.findings("thread:a")[0]["id"]
    assert not d.set_finding("thread:b", fid, "fixed") and d.set_finding("thread:a", fid, "fixed")
    d.drop("thread:a")
    assert d.pins("thread:a") == [] and d.checks("thread:a") == [] and d.pins("thread:b") == ["dos.py"]


def test_recibos_solo_de_comprobaciones_que_se_ejecutaron():
    def run(cmd, code):
        return {"type": "tool", "name": "run_command", "args": {"command": cmd}, "ok": True, "result": f"código de salida {code}\nsalida"}
    r = R.receipts([run("python3 -m pytest -q", 1), run("ls", 0), run("python3 -m pytest -q", 0), run("ruff check .", 1),
                    {"type": "verify_report", "status": "not_run", "footer": "x"}])
    assert [(x["name"], x["state"]) for x in r] == [("python3 -m pytest -q", "passed"), ("ruff check .", "failed")]


def test_un_almacen_antiguo_se_actualiza_sin_perder_hilos(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "h.db")
    db.executescript(T._SCHEMA)
    db.execute("INSERT INTO threads(id, folder_id, title, state, created, updated) VALUES ('t_0123456789ab','f','Antiguo','review_ready',1,1)")
    db.commit()
    db.close()
    t = T.ThreadStore(tmp_path / "h.db").get("t_0123456789ab")
    assert t["title"] == "Antiguo" and t["isolation"] == "none" and t["flow"] == "in_review" and t["worktree"] == {}


def test_borrar_un_hilo_no_toca_al_otro(tmp_path):
    st = T.ThreadStore(tmp_path / "h.db")
    a, b = st.create("f", "Uno"), st.create("f", "Dos")
    st.add_message(a["id"], "user", "de a")
    st.add_message(b["id"], "user", "de b")
    st.delete(a["id"])
    assert st.get(a["id"]) is None and st.messages(a["id"]) == [] and [m["text"] for m in st.messages(b["id"])] == ["de b"]
    with pytest.raises(T.ThreadError):
        st.delete(a["id"])


def test_estado_de_flujo_sigue_al_estado(tmp_path):
    st = T.ThreadStore(tmp_path / "h.db")
    t = st.create("f", "Uno")
    assert t["flow"] == "queued"
    seen = [st.update(t["id"], state=s)["flow"] for s in ("working", "blocked", "review_ready", "failed", "stopped", "done")]
    assert seen == ["planning", "running", "in_review", "in_review", "in_review", "done"]
    assert st.update(t["id"], state="working", flow="running")["flow"] == "running"


# ── worktree ─────────────────────────────────────────────────────────────────

TID = "t_0123456789ab"


def test_worktree_se_crea_copia_lo_elegido_y_no_ensucia_el_repositorio(tmp_path):
    root = repo(tmp_path / "r")
    (root / "ajustes.local").write_text("clave=1")
    (root / "otro.local").write_text("no")
    (root / ".worktreeinclude").write_text("ajustes.local\n")
    git(root, "add", ".worktreeinclude")
    git(root, "commit", "-qm", "incluye")
    wt = W.create(root, TID, tmp_path / "m")
    top = root / W.DIR / TID
    assert wt["path"] == str(top.resolve()) and wt["copied"] == ["ajustes.local"]
    assert (top / "ajustes.local").read_text() == "clave=1" and not (top / "otro.local").exists()
    assert git(root, "status", "--porcelain") == "" and (root / ".gitignore").read_text() == "*.local\n"
    assert W.state(wt)["clean"] is True
    W.remove(wt, root, TID)
    assert not top.exists() and "hilo-" not in git(root, "branch", "-a")


def test_llevar_los_cambios_mezcla_con_lo_mio_y_se_puede_deshacer(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.data.version_store import store_for
    root = repo(tmp_path / "r")
    wt = W.create(root, TID, tmp_path / "m")
    from pathlib import Path
    top = Path(wt["path"])
    (top / "a.txt").write_text("uno\ndos\nTRES\n")
    (top / "nuevo.txt").write_text("nuevo\n")
    (top / "b.txt").unlink()
    git(top, "add", "-A")
    git(top, "commit", "-qm", "el agente confirmó en su rama")
    (root / "a.txt").write_text("UNO\ndos\ntres\n")                     # la persona editó otra línea mientras tanto
    r = W.apply(wt, root, conv_of(TID), "Hilo")
    assert sorted(r["applied"]) == ["a.txt", "b.txt", "nuevo.txt"] and r["conflicts"] == []
    assert (root / "a.txt").read_text() == "UNO\ndos\nTRES\n" and (root / "nuevo.txt").exists() and not (root / "b.txt").exists()
    assert git(root, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main" and git(root, "log", "--oneline").count("\n") == 1     # sin commits
    ov = R.overview(store_for(root), ThreadData(tmp_path / "d.db"), conv_of(TID))
    assert sorted(ov["turns"][0]["files"]) == ["a.txt", "b.txt", "nuevo.txt"]
    store_for(root).rewind(r["cp"])
    assert (root / "a.txt").read_text() == "UNO\ndos\ntres\n" and (root / "b.txt").exists() and not (root / "nuevo.txt").exists()


def test_si_choca_no_se_escribe_nada(tmp_path):
    from pathlib import Path
    root = repo(tmp_path / "r")
    wt = W.create(root, TID, tmp_path / "m")
    (Path(wt["path"]) / "a.txt").write_text("hilo\ndos\ntres\n")
    (Path(wt["path"]) / "nuevo.txt").write_text("x")
    (root / "a.txt").write_text("persona\ndos\ntres\n")
    r = W.apply(wt, root, conv_of(TID), "Hilo")
    assert r["conflicts"] == ["a.txt"] and r["applied"] == [] and not (root / "nuevo.txt").exists()
    assert (root / "a.txt").read_text() == "persona\ndos\ntres\n"


def test_sin_repositorio_no_hay_aislamiento(tmp_path):
    (tmp_path / "suelta").mkdir()
    with pytest.raises(W.WorktreeError):
        W.create(tmp_path / "suelta", TID, tmp_path / "m")


def test_el_agente_escribe_en_su_worktree_y_no_en_la_carpeta_principal(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.core.workspace import Workspace, WorkspaceError
    root = repo(tmp_path / "r")
    wt = W.create(root, TID, tmp_path / "m")
    ws = Workspace(root=wt["path"])
    ws.write("dentro.txt", "ok")
    with pytest.raises(WorkspaceError):
        ws.write(".andromeda/settings.json", "{}")                       # su propia configuración sigue protegida
    from app.core.worktree_guard import check_call
    assert check_call(wt["path"], "write_file", {"path": "dentro.txt"}, effects=True) is None
    assert check_call(wt["path"], "write_file", {"path": str(root / "a.txt")}, effects=True)
    from app.code.project_map import system_layer
    assert all(W.DIR not in str(f.path) for f in Workspace(root=root).list()) and W.DIR not in system_layer(root)


# ── HTTP con turnos reales ───────────────────────────────────────────────────

@pytest.fixture
def cli(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app.routes.agent as ar
    proy = repo(tmp_path / "proy")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c, c.post("/api/code/folders", json={"path": str(proy)}).json()["id"], proy


def esperar(c, tid, cond, t=20):
    fin = time.time() + t
    while time.time() < fin:
        r = c.get(f"/api/code/threads/{tid}").json()
        if cond(r["thread"]):
            return r
        time.sleep(0.05)
    raise AssertionError(r)


def crear(c, fid, tarea, **mas):
    r = c.post("/api/code/threads", json={"folder_id": fid, "task": tarea, "model": "m", "opts": {"permission_mode": "accept_edits"}, **mas})
    assert r.status_code == 200, r.text
    return r.json()["thread"]["id"]


def modelo(barrera=None, vistos=None):
    """Escribe el archivo que se le pide (última palabra) y termina. Con `barrera`, espera a que los dos hilos estén dentro."""
    import asyncio

    async def chat(messages, opts):
        if vistos is not None:
            vistos.append(messages)
        pedido = [m["content"] for m in messages if m["role"] == "user"][-1].split()[-1]
        if any(m["role"] == "tool" for m in messages):
            return ModelReply(f"Hecho {pedido}")
        if barrera is not None:
            await asyncio.to_thread(barrera.wait, 10)
        return ModelReply("", [{"name": "write_file", "arguments": {"path": pedido, "content": pedido}}])
    return chat


def test_dos_hilos_en_paralelo_sin_cruzar_nada(cli, monkeypatch):
    import app.routes.agent as ar
    c, fid, proy = cli
    barrera = threading.Barrier(2)                                       # solo se pasa si los dos trabajan a la vez
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: modelo(barrera))
    assert c.put("/api/code/thread-settings", json={"parallel": 9}).status_code == 422
    assert c.put("/api/code/thread-settings", json={"parallel": 2}).json()["max_active"] == 2
    a = crear(c, fid, "Crea uno.txt", isolation="worktree")
    b = crear(c, fid, "Crea dos.txt", isolation="worktree")
    ra, rb = esperar(c, a, lambda t: t["flow"] == "in_review"), esperar(c, b, lambda t: t["flow"] == "in_review")
    assert not barrera.broken
    assert ra["messages"][-1]["text"].startswith("Hecho uno.txt") and rb["messages"][-1]["text"].startswith("Hecho dos.txt")
    assert not (proy / "uno.txt").exists() and not (proy / "dos.txt").exists()                      # tu carpeta, intacta
    va, vb = c.get(f"/api/code/threads/{a}/review").json(), c.get(f"/api/code/threads/{b}/review").json()
    assert [f["path"] for f in va["files"]] == ["uno.txt"] and [f["path"] for f in vb["files"]] == ["dos.txt"]
    assert va["worktree"]["files"] == ["uno.txt"] and va["folder"] != vb["folder"] != fid
    diff = c.get(f"/api/code/folders/{va['folder']}/changes/{va['turns'][0]['cp']}").json()
    assert [f["path"] for f in diff["files"]] == ["uno.txt"]
    # llevar uno a la carpeta y tirar el otro
    assert c.post(f"/api/code/threads/{a}/worktree", json={"action": "apply"}).status_code == 422
    r = c.post(f"/api/code/threads/{a}/worktree", json={"action": "apply", "confirm": True})
    assert r.status_code == 200 and r.json()["applied"] == ["uno.txt"] and (proy / "uno.txt").read_text() == "uno.txt"
    assert [f["path"] for f in c.get(f"/api/code/threads/{a}/review").json()["files"]] == ["uno.txt"]
    r = c.request("DELETE", f"/api/code/threads/{b}", json={})
    assert r.status_code == 409 and r.json()["code"] == "unsaved"
    assert c.request("DELETE", f"/api/code/threads/{b}", json={"confirm": True}).status_code == 200
    assert c.get(f"/api/code/threads/{b}").status_code == 404 and c.get(f"/api/code/threads/{a}").status_code == 200
    assert not (proy / W.DIR).exists() and git(proy, "status", "--porcelain").strip() == "?? uno.txt"
    assert [f["id"] for f in c.get("/api/code/folders").json()["folders"]] == [fid]


def test_worktree_sin_cambios_se_limpia_solo(cli, monkeypatch):
    import app.routes.agent as ar
    c, fid, proy = cli

    async def chat(messages, opts):
        return ModelReply("Nada que cambiar.")
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)
    tid = crear(c, fid, "Mira la carpeta", isolation="worktree")
    esperar(c, tid, lambda t: t["state"] == "review_ready" and not t["work_folder"])
    assert not (proy / W.DIR).exists()


def test_fijados_llegan_solo_a_su_hilo(cli, monkeypatch):
    import app.routes.agent as ar
    c, fid, proy = cli
    vistos = []
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: modelo(vistos=vistos))
    monkeypatch.setattr(T, "_foreground_busy", lambda *a: True)          # se prepara antes de arrancar
    a, b = crear(c, fid, "Crea uno.txt"), crear(c, fid, "Crea dos.txt")
    assert c.put(f"/api/code/threads/{a}/files", json={"paths": ["../fuera"]}).status_code == 422
    assert c.put(f"/api/code/threads/{a}/files", json={"paths": ["b.txt"]}).json() == {"paths": ["b.txt"]}
    assert c.get(f"/api/code/threads/{b}/files").json() == {"paths": []}
    monkeypatch.setattr(T, "_foreground_busy", lambda *a: False)
    esperar(c, a, lambda t: t["flow"] == "in_review")
    esperar(c, b, lambda t: t["flow"] == "in_review")
    con = {[m["content"] for m in ms if m["role"] == "user"][-1] for ms in vistos if any("ARCHIVOS FIJADOS" in str(m["content"]) for m in ms)}
    assert con == {"Crea uno.txt"}


def test_dos_modelos_locales_distintos_no_coinciden(cli, monkeypatch):
    import app.routes.agent as ar
    c, fid, _ = cli
    entra = threading.Event()
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: _espera(entra))
    c.put("/api/code/thread-settings", json={"parallel": 2})
    a = crear(c, fid, "Primero", isolation="worktree")
    esperar(c, a, lambda t: t["state"] == "working")
    b = crear(c, fid, "Segundo", isolation="worktree", model="otro")
    esperar(c, b, lambda t: t["note"] == "other_model" and t["state"] == "queued")
    entra.set()
    esperar(c, b, lambda t: t["flow"] == "in_review")


def _espera(ev):
    import asyncio

    async def chat(messages, opts):
        await asyncio.to_thread(ev.wait, 10)
        return ModelReply("listo")
    return chat
