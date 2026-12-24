"""PANE-02 fase 2 — backend ConPTY (Windows) con un `pywinpty` FALSO inyectado: se prueba el contrato de `ConPtyBackend` y de
`Terminal` (spawn, entorno mínimo, redimensionado, cierre, límites de salida, degradación). ConPTY real NO se prueba aquí
(contenedor Linux): ver docs/dev/pane02-conpty.md."""
import asyncio
import queue
import re
import types
from pathlib import Path

import pytest

from app.code import pty


class FakeProc:
    """Imita `winpty.PtyProcess`: read bloqueante con EOFError al cerrar, write con eco, setwinsize, isalive, terminate, close."""
    instances: list = []

    def __init__(self, argv, cwd, env, dimensions):
        self.argv, self.cwd, self.env, self.dimensions = argv, cwd, env, dimensions
        self.pid, self.exitstatus = 4242, None
        self.q: queue.Queue = queue.Queue()
        self._alive, self.written, self.calls = True, [], []
        FakeProc.instances.append(self)

    @classmethod
    def spawn(cls, argv, cwd=None, env=None, dimensions=(24, 80)):
        return cls(argv, cwd, env, dimensions)

    def read(self, size=1024):
        try:
            item = self.q.get(timeout=2)
        except queue.Empty:
            return ""
        if item is EOFError:
            raise EOFError
        return item[:size]

    def write(self, s):
        self.written.append(s)
        self.q.put("eco:" + s)

    def setwinsize(self, rows, cols):
        self.dimensions = (rows, cols)
        self.calls.append(("resize", rows, cols))

    def isalive(self):
        return self._alive

    def terminate(self, force=False):
        self.calls.append(("terminate", force))
        self._alive, self.exitstatus = False, 1
        self.q.put(EOFError)

    def close(self, force=False):
        self.calls.append(("close", force))
        self.q.put(EOFError)


@pytest.fixture
def win(monkeypatch):
    FakeProc.instances.clear()
    fake = types.SimpleNamespace(PtyProcess=FakeProc)
    monkeypatch.setattr(pty, "_is_windows", lambda: True)
    monkeypatch.setattr(pty, "_load_winpty", lambda: fake)
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", "tok-secreto")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-no")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "no")
    return FakeProc


def _run(coro):
    return asyncio.run(coro)


def test_spawn_recibe_argv_cwd_dimensiones_y_entorno_minimo(win, tmp_path):
    t = pty.Terminal("a", tmp_path, "f", isolated=False, cols=100, rows=30)
    p = win.instances[0]
    assert isinstance(t.backend, pty.ConPtyBackend)
    assert isinstance(p.argv, list) and p.argv[0].lower().endswith("cmd.exe")
    assert p.cwd == str(tmp_path) and p.dimensions == (30, 100)
    assert p.env["TERM"] == "xterm-256color"
    assert p.env.get("SYSTEMROOT") == r"C:\Windows"
    blob = " ".join(f"{k}={v}" for k, v in p.env.items())
    for malo in ("tok-secreto", "sk-no", "AWS_SECRET"):
        assert malo not in blob
    import os
    assert set(p.env) < set(os.environ) | {"TERM", "COLORTERM"}          # subconjunto: nunca os.environ completo
    assert len(p.env) < len(os.environ)
    t.close()


def test_tamano_inicial_y_resize_se_acotan(win, tmp_path):
    t = pty.Terminal("a", tmp_path, "f", isolated=False, cols=99999, rows=0)
    assert win.instances[0].dimensions == (pty.ROWS_RANGE[0], pty.COLS_RANGE[1])
    t.resize(120, 40)
    t.resize(-5, 10**6)
    assert win.instances[0].calls[-2:] == [("resize", 40, 120), ("resize", pty.ROWS_RANGE[1], pty.COLS_RANGE[0])]
    t.close()


def test_eco_replay_y_limite_de_salida_por_lectura(win, tmp_path):
    async def go():
        t = pty.Terminal("a", tmp_path, "f", isolated=False)
        t.start()
        t.write(b"hola\n")
        for _ in range(100):
            await asyncio.sleep(0.05)
            if b"eco:hola" in t.replay():
                break
        assert b"eco:hola" in t.replay()
        win.instances[0].q.put("é" * 40_000)                        # 2 bytes por carácter: nunca más de CHUNK por lectura
        await asyncio.sleep(0.5)
        assert max(len(c) for c in t.ring) <= pty.CHUNK
        t.close()
    _run(go())


def test_el_anillo_de_recarga_tiene_tope(win, tmp_path):
    t = pty.Terminal("a", tmp_path, "f", isolated=False)
    for _ in range(100):
        t._remember(b"x" * pty.CHUNK)
    assert sum(map(len, t.ring)) <= pty.RING_BYTES + pty.CHUNK
    t.close()


def test_escritura_acotada_y_utf8_invalido_no_revienta(win, tmp_path):
    t = pty.Terminal("a", tmp_path, "f", isolated=False)
    t.write(b"a" * (pty.MAX_WRITE * 2))
    t.write(b"\xff\xfe\x00 ok")
    escrito = win.instances[0].written
    # DBG-039: el pegado grande se trocea (antes se truncaba): 2×MAX_WRITE llega entero en dos escrituras
    assert [len(c) for c in escrito[:2]] == [pty.MAX_WRITE, pty.MAX_WRITE] and "ok" in escrito[2]
    t.close()


def test_cierre_limpio_idempotente_y_libera_la_lectura(win, tmp_path):
    async def go():
        t = pty.Terminal("a", tmp_path, "f", isolated=False)
        t.start()
        await asyncio.sleep(0.1)
        t.close()
        t.close()                                                    # idempotente
        calls = win.instances[0].calls
        assert ("terminate", True) in calls and ("close", True) in calls and calls.count(("close", True)) == 1
        assert not t.alive and t.exit_code == 1
        await asyncio.wait_for(asyncio.gather(t._task, return_exceptions=True), 3)   # el hilo lector termina
    _run(go())


def test_fin_del_proceso_da_eof_y_codigo_de_salida(win, tmp_path):
    async def go():
        t = pty.Terminal("a", tmp_path, "f", isolated=False)
        q = t.attach()
        t.start()
        p = win.instances[0]
        p._alive, p.exitstatus = False, 7
        p.q.put(EOFError)
        assert await asyncio.wait_for(q.get(), 3) is None
        assert t.exit_code == 7
        t.close()
    _run(go())


def test_hub_aplica_tope_y_cierra_todo(win, tmp_path, monkeypatch):
    async def go():
        monkeypatch.setattr(pty, "MAX_TERMINALS", 2)
        hub = pty.Hub()
        hub.create(tmp_path, "f", isolated=False)
        hub.create(tmp_path, "f", isolated=False)
        with pytest.raises(pty.PtyUnavailable):
            hub.create(tmp_path, "f", isolated=False)
        hub.close_all()
        assert not hub.items and all(("terminate", True) in p.calls for p in win.instances)
    _run(go())


def test_has_children_usa_psutil_y_es_mejor_esfuerzo(win, tmp_path, monkeypatch):
    t = pty.Terminal("a", tmp_path, "f", isolated=False)
    monkeypatch.setattr(pty, "_children_alive", lambda pid: pid == 4242)
    assert t.has_children() is True
    monkeypatch.setattr(pty, "_children_alive", lambda pid: False)
    assert t.has_children() is False
    assert pty._children_alive(2**22 + 12345) is False               # pid inexistente: sin excepción
    t.close()


def test_sin_pywinpty_degrada_con_motivo_y_sin_importar_nada_mas(monkeypatch, tmp_path):
    def falta():
        raise ModuleNotFoundError("winpty")
    monkeypatch.setattr(pty, "_is_windows", lambda: True)
    monkeypatch.setattr(pty, "_load_winpty", falta)
    assert pty.conpty_status() == {"supported": False, "backend": "conpty", "reason": "winpty_missing"}
    with pytest.raises(pty.PtyUnavailable) as e:
        pty.make_backend(["cmd"], Path("."), {}, 80, 24)
    assert e.value.reason == "winpty_missing" and "requirements-extras" in str(e.value)


def test_estado_con_y_sin_windows(win, monkeypatch):
    assert pty.conpty_status() == {"supported": True, "backend": "conpty", "reason": ""}
    monkeypatch.setattr(pty, "_is_windows", lambda: False)
    assert pty.conpty_status()["backend"] == "posix"


def test_el_endpoint_informa_backend_y_motivo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from starlette.testclient import TestClient

    from app import create_app
    app = create_app()
    monkeypatch.setattr(pty, "conpty_status", lambda: {"supported": False, "backend": "conpty", "reason": "winpty_missing"})
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        d = c.get("/api/code/terminals").json()
    assert d["supported"] is False and d["reason"] == "winpty_missing" and d["backend"] == "conpty"


def test_pywinpty_es_extra_opcional_solo_windows_y_no_hay_import_de_modulo():
    raiz = Path(__file__).resolve().parents[1]
    ex = (raiz / "backend/requirements-extras.txt").read_text(encoding="utf-8")
    assert re.search(r'^pywinpty~=[\d.]+; sys_platform == "win32"', ex, re.M)
    for f in ("requirements.txt", "requirements-desktop.txt"):
        assert "winpty" not in (raiz / "backend" / f).read_text(encoding="utf-8").lower()
    src = (raiz / "backend/app/code/pty.py").read_text(encoding="utf-8")
    assert not re.search(r"^(import|from) winpty", src, re.M)         # solo importación perezosa dentro de la función
