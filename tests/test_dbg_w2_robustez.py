"""DBG W2 (maestro ver4.2 §7.1): robustez y rendimiento. Cada prueba falla sin su cambio."""
import asyncio
import gc
import os
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.core import workspace as wsmod
from app.core.workspace import Workspace


def _app(router, prefix):
    a = FastAPI()
    a.include_router(router, prefix=prefix)
    return a


def _call(app, metodo, url, **kw):
    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            return await c.request(metodo, url, **kw)
    return asyncio.run(main())


# ── DBG-050 / DBG-051 ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def ficheros(tmp_path, monkeypatch):
    from app.routes import files as rf
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    (tmp_path / "ws").mkdir()
    return rf, _app(rf.router, "/api/files")


def test_dbg050_versions_y_storage_corren_fuera_del_bucle(ficheros, monkeypatch):
    rf, app = ficheros
    hilos = []

    class VS:
        db = None

        def history(self, p):
            hilos.append(threading.current_thread().name)
            return []

        def diff(self, a, b):
            hilos.append(threading.current_thread().name)
            return ""
    monkeypatch.setattr(rf, "_vs", lambda: VS())
    (Path(os.environ["ANDROMEDA_WORKSPACE"]) / "a.txt").write_text("x", encoding="utf-8")
    assert _call(app, "GET", "/api/files/versions", params={"path": "a.txt"}).status_code == 200
    assert _call(app, "GET", "/api/files/versions/diff").status_code == 200
    assert hilos and all(h != threading.main_thread().name and h.startswith("andromeda-files") for h in hilos)


def test_dbg051_storage_cuenta_en_sql_y_clean_valida(ficheros):
    rf, app = ficheros
    w = Workspace(root=Path(os.environ["ANDROMEDA_WORKSPACE"]))
    cp = w.versions.begin("manual", "a", "a")
    w.versions.begin("manual", "b", "b")
    w.versions.pin(cp)
    r = _call(app, "GET", "/api/files/storage").json()
    assert r["checkpoints"] == 2 and r["pinned"] == 1 and r["oldest"] is not None
    assert _call(app, "POST", "/api/files/storage/clean", json={"keep": "abc"}).status_code == 400
    assert _call(app, "POST", "/api/files/storage/clean", json={"keep": None, "days": [1]}).status_code == 400
    assert _call(app, "POST", "/api/files/storage/clean", json={"keep": 10, "days": 30}).status_code == 200


# ── DBG-049 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg049_context_block_usa_cache_y_se_invalida_al_escribir(tmp_path, monkeypatch):
    wsmod._CTX_CACHE.clear()
    w = Workspace(root=tmp_path, versions=False)
    w.write("a.md", "uno")
    llamadas = []
    original = Workspace.list

    def contado(self, *a, **k):
        llamadas.append(1)
        return original(self, *a, **k)
    monkeypatch.setattr(Workspace, "list", contado)
    b1 = w.context_block()
    b2 = w.context_block()
    assert b1 == b2 and len(llamadas) == 1                         # el segundo prompt no recorre el disco
    w.write("b.md", "dos")                                         # una escritura invalida
    b3 = w.context_block()
    assert "b.md" in b3 and len(llamadas) == 2
    real = time.monotonic
    monkeypatch.setattr(wsmod.time, "monotonic", lambda: real() + wsmod._CTX_TTL_S + 1)   # caduca por TTL
    w.context_block()
    assert len(llamadas) == 3


def test_dbg049_cache_separada_por_raiz_y_con_tope(tmp_path):
    wsmod._CTX_CACHE.clear()
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    wa, wb = Workspace(root=a, versions=False), Workspace(root=b, versions=False)
    wa.write("solo_a.md", "x")
    assert "solo_a.md" in wa.context_block() and "solo_a.md" not in wb.context_block()
    for i in range(wsmod._CTX_MAX + 5):
        wb.context_block(max_files=i + 100)
    assert len(wsmod._CTX_CACHE) <= wsmod._CTX_MAX


# ── DBG-037 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name != "posix", reason="PTY posix")
def test_dbg037_pty_con_descriptor_mayor_de_1024_no_revienta(tmp_path):
    import resource
    from app.code import pty as P
    blando, duro = resource.getrlimit(resource.RLIMIT_NOFILE)
    objetivo = 4096 if duro == resource.RLIM_INFINITY else min(4096, duro)
    if objetivo < 1200:
        pytest.skip("RLIMIT_NOFILE demasiado bajo")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(blando, objetivo), duro))
    relleno = []
    try:
        while not relleno or relleno[-1] < 1100:          # hasta pasar de 1024, haya los que haya abiertos; dentro del try para cerrarlos siempre
            relleno.append(os.open(os.devnull, os.O_RDONLY))
        b = P.PosixBackend(["/bin/sh", "-c", "echo hola; sleep 0.2"], tmp_path, {"PATH": "/usr/bin:/bin"}, 80, 24)
        try:
            assert b.fd >= 1024, b.fd
            salida, t0 = b"", time.time()
            while time.time() - t0 < 5:
                d = b.read(0.2)
                if d is None:
                    break
                salida += d
            assert b"hola" in salida
        finally:
            b.close()
    finally:
        for fd in relleno:
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, (blando, duro))


@pytest.mark.skipif(os.name != "posix", reason="PTY posix")
def test_dbg037_eof_devuelve_none_no_bucle_infinito(tmp_path):
    from app.code import pty as P
    b = P.PosixBackend(["/bin/sh", "-c", "exit 0"], tmp_path, {"PATH": "/usr/bin:/bin"}, 80, 24)
    try:
        t0, r = time.time(), b""
        while r is not None and time.time() - t0 < 5:
            r = b.read(0.2)
        assert r is None
    finally:
        b.close()


# ── DBG-039 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg039_conpty_no_corrompe_un_caracter_partido_entre_escrituras():
    from app.code import pty as P

    class FakeP:
        pid = 1

        def __init__(self):
            self.escrito = []

        def write(self, t):
            self.escrito.append(t)

    class FakeWinpty:
        class PtyProcess:
            @staticmethod
            def spawn(*a, **k):
                return FakeP()
    b = P.ConPtyBackend(FakeWinpty, ["x"], Path("."), {}, 80, 24)
    raw = "é".encode()                                   # 2 bytes
    b.write(raw[:1])
    b.write(raw[1:])
    assert "".join(b._p.escrito) == "é"


# ── DBG-040 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg040_la_sonda_del_sandbox_corre_en_otro_hilo(monkeypatch):
    from app.agent import sandbox
    from app.routes import code as rc
    hilos = []

    def sonda():
        hilos.append(threading.current_thread())
        return sandbox.SandboxInfo("none", False, "unrestricted", False, "unrestricted", "x")
    monkeypatch.setattr(sandbox, "detect", sonda)
    assert _call(_app(rc.router, ""), "GET", "/api/code/terminals").status_code == 200
    assert hilos and all(h is not threading.main_thread() for h in hilos)


# ── DBG-036 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg036_purga_de_papelera_por_antiguedad(tmp_path):
    from app.core.storage_report import purge_trash
    t = tmp_path / ".andromeda_trash"
    t.mkdir()
    ahora = time.time()
    viejo = f"{int((ahora - 40 * 86400) * 1000)}.v2__viejo.txt"
    reciente = f"{int((ahora - 2 * 86400) * 1000)}.v2__nuevo.txt"
    legado = f"{int((ahora - 50 * 86400) * 1000)}__legado.txt"
    for n in (viejo, reciente, legado, "sin-fecha.txt"):
        (t / n).write_text("x" * 10, encoding="utf-8")
    (t / f"{int((ahora - 60 * 86400) * 1000)}.v2__carpeta").mkdir()
    r = purge_trash(tmp_path, 30, now=ahora)
    assert r["removed"] == 3 and r["bytes_freed"] >= 20
    assert sorted(p.name for p in t.iterdir()) == sorted([reciente, "sin-fecha.txt"])
    assert purge_trash(tmp_path, 0)["removed"] == 0                    # 0 = sin límite


# ── DBG-035 (absorbida por N42-005): `~$doc.docx` vuelve a su sitio ─────────────────────────────────────────────
def test_dbg035_tilde_dolar_se_restaura_en_su_ruta(tmp_path):
    w = Workspace(root=tmp_path, versions=False)
    w.write("docs/~$a.docx", "x")
    tid = w.delete("docs/~$a.docx")["trash_id"]
    assert w.restore(tid).path == "docs/~$a.docx"


# ── DBG-033 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta,ok", [
    ("D:\\Proyectos", True), ("D:\\", False), ("E:\\datos\\app", True),
    ("C:\\Windows", False), ("C:\\Windows\\System32", False), ("C:\\Program Files\\X", False), ("C:\\Program Files (x86)\\Y", False),
    ("C:\\Users\\otro\\Docs", False), ("C:\\Users\\pau", False), ("C:\\Users\\pau\\Docs", True), ("C:\\Users\\pau\\AppData\\Roaming", False),
    ("C:\\Users\\pau\\.ssh", False), ("C:\\Proyectos", True), ("relativa", False)])
def test_dbg033_reglas_windows(ruta, ok):
    problema = wsmod._choice_problem_windows(ruta, "C:\\Users\\pau")
    assert (problema is None) is ok, problema


# ── DBG-032 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg032_set_workspace_choice_es_atomico(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Proj").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    usados = []
    from app.core import fsutil
    orig = fsutil.atomic_write_json
    monkeypatch.setattr(fsutil, "atomic_write_json", lambda *a, **k: (usados.append(a[0]), orig(*a, **k))[1])
    assert wsmod.workspace_choice_problem(str(home / "Proj")) is None
    wsmod.set_workspace_choice(str(home / "Proj"))
    assert usados and usados[0].name == "workspace.json"
    assert not list((tmp_path / "datos").glob("*.tmp*"))


# ── DBG-034 ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("ruta,prov", [
    ("/Users/pau/Library/Mobile Documents/com~apple~CloudDocs/Andromeda", "icloud"), ("C:\\Users\\pau\\OneDrive\\Escritorio\\A", "onedrive"),
    ("/Users/pau/Dropbox/trabajo", "dropbox"), ("/Users/pau/Desktop/Andromeda", None), ("/home/pau/proyectos", None)])
def test_dbg034_detecta_carpeta_sincronizada(ruta, prov):
    assert wsmod.sync_provider(ruta) == prov


def test_dbg034_root_informa_del_proveedor(ficheros):
    rf, app = ficheros
    assert "sync_provider" in _call(app, "GET", "/api/files/root").json()


# ── DBG-042 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_dbg042_sesiones_con_tope_lru(monkeypatch):
    from app.core import permissions as perm
    monkeypatch.setattr(perm, "MAX_SESSIONS", 5)
    perm._SESSIONS.clear()
    for i in range(5):
        perm.session_for(f"c{i}", new=True)
    perm.session_for("c0")                                  # c0 se usa: pasa a ser la más reciente
    perm.session_for("c5", new=True)
    assert len(perm._SESSIONS) == 5 and "c0" in perm._SESSIONS and "c1" not in perm._SESSIONS
    perm._SESSIONS.clear()


def test_dbg042_candados_se_liberan_pero_siguen_excluyendo_mientras_se_usan(tmp_path):
    from app.core import fsutil
    p = tmp_path / "x.json"
    with fsutil.locked(p):
        lk = fsutil._lock_for(p)
        assert lk is fsutil._lock_for(p)                    # mismo candado mientras alguien lo usa
    del lk
    gc.collect()
    assert os.path.abspath(str(p)) not in fsutil._locks      # sin usuarios, la entrada desaparece


# ── DBG-041 (decisión documentada) ──────────────────────────────────────────────────────────────────────────────
def test_dbg041_los_ajustes_siempre_dan_workspace_write_y_auto_igual_a_accept_edits():
    from app.core import permissions as perm
    base = {"sandbox": {"network": {"mode": "off", "allowed_domains": []}}, "permissions": {"deny": []}}
    pol = {m: perm.Policy.from_settings({**base, "permissions": {"mode": m, "deny": []}}) for m in ("never", "manual", "accept_edits", "auto")}
    assert {p.sandbox for p in pol.values()} == {perm.Sandbox.WORKSPACE_WRITE}
    assert pol["auto"].approval == pol["accept_edits"].approval == perm.Approval.ASK_ON_RISK
