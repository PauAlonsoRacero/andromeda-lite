"""§4.26 / Anexo D — almacén de versiones. 19 casos del prototipo + los de §4.26-7."""
import hashlib
import multiprocessing
import os
import sys
import threading
import time
import zipfile

import pytest

from app.core import version_store as vs
from app.core.version_store import VersionError, VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    s = VersionStore(root, tmp_path / "store")
    yield s
    s.close()


def rd(st, rel):
    return (st.root / rel).read_bytes()


def test_modificar_y_deshacer_un_turno(st):
    (st.root / "a.txt").write_text("uno")
    cp = st.begin("c", "t1")
    st.write(cp, "a.txt", b"dos")
    st.write(cp, "b.txt", b"nuevo")
    assert rd(st, "a.txt") == b"dos"
    r = st.restore(cp)
    assert not r["conflicts"] and rd(st, "a.txt") == b"uno" and not (st.root / "b.txt").exists()


def test_borrar_y_recuperar(st):
    (st.root / "a.txt").write_text("hola")
    cp = st.begin("c", "t")
    st.delete(cp, "a.txt")
    assert not (st.root / "a.txt").exists()
    st.restore(cp)
    assert rd(st, "a.txt") == b"hola"


def test_deshacer_el_deshacer(st):
    (st.root / "a.txt").write_text("uno")
    cp = st.begin("c", "t")
    st.write(cp, "a.txt", b"dos")
    undo = st.restore(cp)["undo_cp"]
    assert rd(st, "a.txt") == b"uno"
    st.restore(undo)
    assert rd(st, "a.txt") == b"dos"


def test_conflicto_por_edicion_externa_y_force_guarda_lo_editado(st):
    (st.root / "a.txt").write_text("uno")
    cp = st.begin("c", "t")
    st.write(cp, "a.txt", b"dos")
    (st.root / "a.txt").write_text("editado a mano")
    r = st.restore(cp)
    assert r["conflicts"] == ["a.txt"] and r["undo_cp"] is None and rd(st, "a.txt") == b"editado a mano"
    r = st.restore(cp, force=True)
    assert rd(st, "a.txt") == b"uno"
    st.restore(r["undo_cp"], force=True)
    assert rd(st, "a.txt") == b"editado a mano"


def test_docx_binario_ida_y_vuelta_y_diff_binario(st):
    p = st.root / "d.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    original = p.read_bytes() + b"\0\1\2"
    p.write_bytes(original)
    cp = st.begin("c", "t")
    r = st.write(cp, "d.docx", original + b"\0\0")
    assert "binario" in st.diff(r["before"], r["after"])
    st.restore(cp)
    assert p.read_bytes() == original


def test_diff_de_texto(st):
    (st.root / "a.txt").write_text("uno\ndos\n")
    cp = st.begin("c", "t")
    r = st.write(cp, "a.txt", b"uno\ntres\n")
    d = st.diff(r["before"], r["after"])
    assert "-dos" in d and "+tres" in d


def test_20_archivos_iguales_un_objeto(st):
    cp = st.begin("c", "t")
    for i in range(20):
        st.write(cp, f"f{i}.txt", b"mismo contenido")
    assert len(list((st.dir / "objects").glob("*/*"))) == 1


def test_escritura_sin_cambios_no_crea_version(st):
    (st.root / "a.txt").write_text("x")
    cp = st.begin("c", "t")
    assert st.write(cp, "a.txt", b"x")["op"] == "noop"
    assert st.history("a.txt") == []


@pytest.mark.parametrize("ruta", ["../fuera.txt", "/etc/passwd", "a/../../x"])
def test_rutas_fuera_del_workspace(st, ruta):
    with pytest.raises(VersionError):
        st.write(st.begin("c", "t"), ruta, b"x")


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_symlink_rechazado(st, tmp_path):
    (tmp_path / "real.txt").write_text("r")
    os.symlink(tmp_path / "real.txt", st.root / "l.txt")
    with pytest.raises(VersionError, match="simbólicos"):
        st.write(st.begin("c", "t"), "l.txt", b"x")


def test_archivo_enorme_no_pierde_el_original(st, monkeypatch):
    monkeypatch.setattr(vs, "MAX_FILE_BYTES", 10)
    (st.root / "g.txt").write_bytes(b"x" * 50)
    with pytest.raises(VersionError):
        st.write(st.begin("c", "t"), "g.txt", b"y")
    assert rd(st, "g.txt") == b"x" * 50
    with pytest.raises(VersionError):
        st.write(st.begin("c", "t"), "h.txt", b"y" * 50)


def test_fallo_de_replace_deja_original_sin_temporales(st, monkeypatch):
    (st.root / "a.txt").write_text("orig")

    def boom(*a, **k):
        raise OSError("fallo simulado")
    monkeypatch.setattr(vs.os, "replace", boom)
    with pytest.raises(OSError):
        st.write(st.begin("c", "t"), "a.txt", b"nuevo")
    monkeypatch.undo()
    assert rd(st, "a.txt") == b"orig"
    assert not [f for f in st.root.iterdir() if f.name.startswith(".andromeda-tmp-")]


def test_objeto_alterado_se_detecta(st):
    (st.root / "a.txt").write_text("uno")
    cp = st.begin("c", "t")
    r = st.write(cp, "a.txt", b"dos")
    obj = st.dir / "objects" / r["before"][:2] / r["before"][2:]
    obj.write_bytes(vs.zlib.compress(b"otra cosa"))
    with pytest.raises(VersionError, match="dañada"):
        st.restore(cp)
    obj.write_bytes(b"basura")
    with pytest.raises(VersionError, match="dañada"):
        st._get(r["before"])


def test_gc_por_numero_y_antiguedad(st):
    cps = []
    for i in range(5):
        cp = st.begin("c", f"t{i}")
        st.write(cp, "a.txt", f"v{i}".encode())
        cps.append(cp)
    r = st.gc(keep=2)
    assert len(st.checkpoints()) == 2 and r["objects_removed"] >= 1
    st.db.execute("UPDATE checkpoints SET created=?", (time.time() - 40 * 86400,))
    st.gc()
    assert st.checkpoints() == [] and st.size() == 0


def test_gc_no_borra_versiones_fijadas(st):
    cp1 = st.begin("c", "t1")
    st.write(cp1, "a.txt", b"entregada")
    st.pin(cp1, "Entregada al cliente")
    for i in range(3):
        st.write(st.begin("c", f"t{i}"), "a.txt", f"v{i}".encode())
    st.db.execute("UPDATE checkpoints SET created=?", (time.time() - 90 * 86400,))
    st.gc(keep=1)
    assert [c["id"] for c in st.checkpoints()] == [cp1]
    assert st.checkpoints()[0]["label"] == "Entregada al cliente"


def test_gc_respeta_tope_de_tamano(st):
    for i in range(4):
        st.write(st.begin("c", f"t{i}"), "a.txt", os.urandom(2000))
    st.gc(max_bytes=2500)
    assert st.size_live() <= 2500


def test_cuatro_hilos_120_cambios(st):
    def trabajo(n):
        cp = st.begin("c", f"h{n}")
        for i in range(30):
            st.write(cp, f"h{n}_{i}.txt", f"{n}-{i}".encode())
    hs = [threading.Thread(target=trabajo, args=(n,)) for n in range(4)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    assert st.db.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == 120


def test_500_archivos_se_versionan_y_deshacen(st):
    cp = st.begin("c", "t")
    for i in range(500):
        st.write(cp, f"d{i % 10}/f{i}.txt", f"contenido {i}".encode())
    r = st.restore(cp)
    assert len(r["restored"]) == 500 and not list(st.root.rglob("*.txt"))


# ── §4.26-7: lo que el prototipo no resolvía ────────────────────────────────
def test_mayusculas_y_unicode_misma_clave(st):
    st._mode = "c1n1"                                # N42-007: la clave depende del volumen; aquí, uno insensible (macOS/Windows)
    cp = st.begin("c", "t")
    st.write(cp, "Café.txt", b"1")
    st.write(cp, "Café.txt", b"2")                   # NFD vs NFC (macOS)
    assert len(st.history("café.txt")) == 2 and len(st.history("CAFÉ.TXT")) == 2


def test_enlace_duro_rechazado(st, tmp_path):
    (st.root / "a.txt").write_text("a")
    try:
        os.link(st.root / "a.txt", st.root / "b.txt")
    except OSError:
        pytest.skip("sin enlaces duros")
    with pytest.raises(VersionError, match="duros"):
        st.write(st.begin("c", "t"), "a.txt", b"x")
    assert rd(st, "a.txt") == b"a"


def test_move_conserva_linaje_y_se_deshace(st):
    (st.root / "a.txt").write_text("hola")
    cp = st.begin("c", "t")
    st.move(cp, "a.txt", "sub/b.txt")
    assert not (st.root / "a.txt").exists() and rd(st, "sub/b.txt") == b"hola"
    ch = st.changes(cp)
    assert len(ch) == 1 and ch[0]["op"] == "move" and ch[0]["src"] == "a.txt"
    assert not st.restore(cp)["conflicts"]
    assert rd(st, "a.txt") == b"hola" and not (st.root / "sub/b.txt").exists()
    with pytest.raises(VersionError):
        st.move(st.begin("c", "t2"), "nada.txt", "x.txt")


def test_move_no_pisa_destino(st):
    (st.root / "a.txt").write_text("a")
    (st.root / "b.txt").write_text("b")
    with pytest.raises(VersionError, match="destino"):
        st.move(st.begin("c", "t"), "a.txt", "b.txt")


def _proc(args):
    root, store, n = args
    s = VersionStore(root, store)
    cp = s.begin("c", f"p{n}")
    for i in range(25):
        s.write(cp, f"p{n}_{i}.txt", f"{n}{i}".encode())
    s.close()


def test_dos_procesos_a_la_vez(tmp_path):
    root, store = tmp_path / "ws", tmp_path / "store"
    root.mkdir()
    VersionStore(root, store).close()
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(2) as pool:
        pool.map(_proc, [(root, store, 1), (root, store, 2)])
    s = VersionStore(root, store)
    assert s.db.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == 50
    assert len(list(root.glob("*.txt"))) == 50
    s.close()


def test_hash_del_contenido(st):
    cp = st.begin("c", "t")
    r = st.write(cp, "a.txt", b"abc")
    assert r["after"] == hashlib.sha256(b"abc").hexdigest()


# ── API ─────────────────────────────────────────────────────────────────────
def test_api_versiones_diff_y_deshacer(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        c.post("/api/files/write", json={"path": "a.txt", "content": "uno\n"})
        c.post("/api/files/write", json={"path": "a.txt", "content": "dos\n"})
        v = c.get("/api/files/versions", params={"path": "a.txt"}).json()["versions"]
        assert [x["op"] for x in v] == ["modify", "create"]
        d = c.get("/api/files/versions/diff", params={"a": v[0]["before"], "b": v[0]["after"]}).json()["diff"]
        assert "-uno" in d and "+dos" in d
        cp = v[0]["cp"]
        assert any(x["id"] == cp for x in c.get("/api/files/checkpoints").json()["checkpoints"])
        assert c.post(f"/api/files/checkpoints/{cp}/restore", json={}).status_code == 200
        assert c.get("/api/files/read", params={"path": "a.txt"}).json()["content"] == "uno\n"
        assert c.get("/api/files/versions", params={"path": "../x"}).status_code == 400


def test_documentos_generados_y_herramientas_mcp_pasan_por_el_almacen(tmp_path, monkeypatch):
    import asyncio

    from app.core.file_actions import execute_actions
    from app.core.workspace import Workspace
    from app.mcp.builtin_tools import call_builtin
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    (tmp_path / "w").mkdir()
    ws = Workspace(root=(tmp_path / "w").resolve())
    execute_actions('```andromeda:write path="i.docx"\nUno\n```', ws)
    execute_actions('```andromeda:write path="i.docx"\nDos\n```', ws)
    assert [h["op"] for h in ws.versions.history("i.docx")] == ["modify", "create"]
    asyncio.run(call_builtin("write_file", {"path": "t.txt", "content": "a"}))
    asyncio.run(call_builtin("append_file", {"path": "t.txt", "content": "b"}))
    asyncio.run(call_builtin("edit_file", {"path": "t.txt", "find": "ab", "replace": "X"}))
    assert (tmp_path / "w" / "t.txt").read_text() == "X" and len(ws.versions.history("t.txt")) == 3
    asyncio.run(call_builtin("delete_file", {"path": "t.txt"}))
    assert not (tmp_path / "w" / "t.txt").exists() and (tmp_path / "w" / ".andromeda_trash").exists()


def test_rc14_scope_conflict_redo(st, tmp_path):
    cp = st.begin("chat", "one")
    st.write(cp, "a.txt", b"v1")
    st.write(cp, "b.txt", b"v1")
    cp = st.begin("chat", "two")
    st.write(cp, "a.txt", b"v2")
    old = st.restore_manifest(cp, "chat")
    st.write(cp, "b.txt", b"v2")
    with pytest.raises(VersionError):
        st.restore_confirmed(cp, "chat", old, ["a.txt"])
    manifest = st.restore_manifest(cp, "chat")
    for conv, paths in [("other", ["b.txt"]), ("chat", []), ("chat", ["c.txt"])]:
        with pytest.raises(VersionError):
            st.restore_confirmed(cp, conv, manifest, paths)
    a, b = [tmp_path / "ws" / p for p in ["a.txt", "b.txt"]]
    b.write_bytes(b"manual")
    assert st.restore_confirmed(cp, "chat", manifest, ["a.txt", "b.txt"])["conflicts"] == ["b.txt"]
    assert a.read_bytes() == b"v2"
    undo = st.restore_confirmed(cp, "chat", manifest, ["a.txt"])["undo_cp"]
    assert a.read_bytes() == b"v1"
    st.restore_confirmed(undo, "chat", st.restore_manifest(undo, "chat"), ["a.txt"])
    assert a.read_bytes() == b"v2" and b.read_bytes() == b"manual"
