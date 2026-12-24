"""CORE-05 (Plan Maestro v10): sin procesos huérfanos tras cerrar, tareas periódicas medidas y registro rotado."""
import asyncio
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from app.core import paths, periodic, processes

RAIZ = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(sys.platform == "win32", reason="grupos de procesos POSIX")


def _vivo(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    st = Path(f"/proc/{pid}/status")
    if st.exists() and "\nState:\tZ" in st.read_text(encoding="utf-8"):
        return False                                   # zombi: terminó (en un contenedor el init no siempre lo recoge)
    try:
        return os.waitpid(pid, os.WNOHANG)[0] == 0
    except ChildProcessError:
        return True


def _con_nieto():
    """Proceso con un hijo propio (como npx → node): el cierre debe llevarse a los dos."""
    codigo = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print(p.pid, flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", codigo], stdout=subprocess.PIPE, text=True, start_new_session=True)
    nieto = int(p.stdout.readline())
    return p, nieto


@posix
def test_cierre_normal_sin_huerfanos():
    p, nieto = _con_nieto()
    processes.register(p, "mcp:prueba")
    assert processes.terminate_all(timeout=3, owner_prefix="mcp:prueba") == 1
    time.sleep(0.2)
    assert not _vivo(p.pid) and not _vivo(nieto)
    assert all(c.owner != "mcp:prueba" for c in processes.children())


@posix
def test_proceso_que_ignora_sigterm_se_fuerza():
    p = subprocess.Popen([sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(1, flush=True); time.sleep(60)"],
                         stdout=subprocess.PIPE, text=True, start_new_session=True)
    p.stdout.readline()
    processes.register(p, "mcp:terco")
    t0 = time.time()
    processes.terminate_all(timeout=0.5, owner_prefix="mcp:terco")
    assert time.time() - t0 < 5 and p.poll() is not None


@posix
def test_cierre_forzado_por_excepcion_limpia_al_salir(tmp_path):
    """La app muere por una excepción no capturada: el `atexit` del registro cierra igualmente a los hijos."""
    pidfile = tmp_path / "pids"
    guion = textwrap.dedent(f"""
        import subprocess, sys
        sys.path.insert(0, {str(RAIZ / 'backend')!r})
        from app.core import processes
        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        processes.register(p, 'mcp:x')
        open({str(pidfile)!r}, 'w').write(str(p.pid))
        raise RuntimeError('fallo inesperado')
    """)
    r = subprocess.run([sys.executable, "-c", guion], capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "fallo inesperado" in r.stderr
    pid = int(pidfile.read_text())
    time.sleep(0.3)
    assert not _vivo(pid), "el hijo quedó huérfano tras el cierre forzado"


def test_no_toca_procesos_que_no_lanzo():
    ajeno = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        processes.terminate_all(timeout=0.5)
        assert ajeno.poll() is None                                   # no estaba registrado: sigue vivo
    finally:
        ajeno.kill()
        ajeno.wait()


def test_mcp_y_ollama_se_registran():
    src = (RAIZ / "backend/app/mcp/protocol.py").read_text(encoding="utf-8")
    assert 'register(self._process, f"mcp:{self.server_id}"' in src and "unregister(self._process)" in src
    d = (RAIZ / "desktop.py").read_text(encoding="utf-8")
    assert '_procs.register(_ollama, "ollama"' in d
    assert "pkill" not in d and "killall" not in d                    # nunca por nombre


def test_tarea_periodica_se_mide_y_se_pausa_en_reposo(monkeypatch):
    from app.core import activity
    llamadas = []
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 0.0)

    async def _nada(s):
        return None
    asyncio.run(periodic.run_every("prueba_activa", 1, lambda: llamadas.append(1), pause_when_idle_s=60, sleep=_nada, max_runs=3))
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 10_000.0)
    asyncio.run(periodic.run_every("prueba_reposo", 1, lambda: llamadas.append(2), pause_when_idle_s=60, sleep=_nada, max_runs=3))
    st = periodic.stats()
    assert st["prueba_activa"]["runs"] == 3 and st["prueba_activa"]["total_ms"] >= 0
    assert st["prueba_reposo"]["runs"] == 0 and st["prueba_reposo"]["skipped_idle"] == 3
    assert llamadas == [1, 1, 1]


def test_rotacion_del_registro(tmp_path):
    log = tmp_path / "andromeda.log"
    for i in range(5):
        log.write_bytes(b"x" * 2000 + str(i).encode())
        assert paths.rotate_file(log, max_bytes=1000, keep=3)
    nombres = sorted(p.name for p in tmp_path.iterdir())
    assert nombres == ["andromeda.log.1", "andromeda.log.2", "andromeda.log.3"]
    assert (tmp_path / "andromeda.log.1").read_bytes().endswith(b"4")
    log.write_text("pequeño")
    assert paths.rotate_file(log, max_bytes=1000) is False
    assert "rotate_file(LOG_PATH)" in (RAIZ / "desktop.py").read_text(encoding="utf-8")
