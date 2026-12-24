"""DBG-038: la terminal POSIX se lee con add_reader (sin hilo de sondeo por terminal) y las inactivas se recogen solas."""
import asyncio
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="PTY POSIX")


def _terminal(tmp_path):
    from app.code.pty import Terminal
    return Terminal("t1", tmp_path, "f", isolated=False)


def test_la_salida_llega_sin_usar_el_pool_de_hilos(tmp_path, monkeypatch):
    async def run():
        loop = asyncio.get_running_loop()

        def prohibido(*a, **k):
            raise AssertionError("no debe haber lectura en el pool de hilos")
        monkeypatch.setattr(loop, "run_in_executor", prohibido)
        t = _terminal(tmp_path)
        q = t.attach()
        t.start()
        t.write(b"echo hola-dbg038\n")
        vistos = b""
        try:
            for _ in range(50):
                vistos += await asyncio.wait_for(q.get(), 5) or b""
                if b"hola-dbg038" in vistos:
                    break
        finally:
            t.close()
        return vistos
    assert b"hola-dbg038" in asyncio.run(run())


def test_eof_cierra_el_flujo_y_deja_codigo_de_salida(tmp_path):
    async def run():
        t = _terminal(tmp_path)
        q = t.attach()
        t.start()
        t.write(b"exit 3\n")
        while True:
            if await asyncio.wait_for(q.get(), 5) is None:
                break
        await asyncio.wait_for(t._task, 5)
        code = t.exit_code
        t.close()
        return code
    assert asyncio.run(run()) == 3


def test_close_quita_el_lector_antes_de_cerrar_el_fd(tmp_path):
    async def run():
        loop = asyncio.get_running_loop()
        t = _terminal(tmp_path)
        t.start()
        await asyncio.sleep(0.2)
        fd = t.backend.fileno()
        quitados = []
        orig = loop.remove_reader
        loop.remove_reader = lambda f: (quitados.append(f), orig(f))[1]
        t.close()
        await asyncio.sleep(0.2)
        assert fd in quitados and t._vigilado is None
        assert t._task.done()
    asyncio.run(run())


def test_sin_descriptor_se_conserva_el_sondeo(tmp_path):
    """ConPTY (Windows) no tiene fileno: la lectura sigue por el pool de hilos."""
    from app.code.pty import Terminal

    class Falso:
        pid = 0
        def read(self, timeout):
            return None
        def alive(self): return False
        def returncode(self): return 0
        def close(self): pass

    async def run():
        t = Terminal.__new__(Terminal)
        t.backend, t.queue, t.exit_code, t._vigilado = Falso(), None, None, None
        t._remember = lambda d: None
        await t._pump()
        return t.exit_code
    assert asyncio.run(run()) == 0


def test_hf121_el_codigo_de_salida_no_se_pierde_si_el_eof_llega_antes(tmp_path):
    from app.code.pty import Terminal

    class Lento:
        pid, vueltas = 0, 0
        def read(self, timeout):
            return None
        def alive(self):
            self.vueltas += 1
            return self.vueltas < 4
        def returncode(self): return None if self.vueltas < 4 else 3
        def close(self): pass

    async def run():
        t = Terminal.__new__(Terminal)
        t.backend, t.queue, t.exit_code, t._vigilado = Lento(), None, None, None
        await t._pump()
        return t.exit_code
    assert asyncio.run(run()) == 3


def test_el_reap_es_una_tarea_periodica_y_se_cancela_al_apagar():
    src = (Path(__file__).resolve().parents[1] / "backend/app/__init__.py").read_text(encoding="utf-8")
    assert '_run_every("pty_reap", 60, _hub.reap, pause_when_idle_s=0)' in src
    assert '"_pty_reap_task"' in src
