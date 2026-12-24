"""N41-003 (salida acotada mientras se lee), N41-004 (AppContainer y stdin de hooks), N41-005 (cancelación/fallos tras el spawn
cierran el árbol y el Job una vez), N41-016 (Job fallido: sin handles filtrados y con aviso). Todo con el aislamiento del SO
neutralizado (`NONE`) para que valga en cualquier Linux; Windows/AppContainer/ConPTY reales NO se prueban aquí."""
import asyncio
import os
import subprocess
import sys
import tracemalloc
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agent import commands, sandbox
from app.agent.tools import ToolError

PY = sys.executable


@pytest.fixture(autouse=True)
def sin_aislamiento(monkeypatch):
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.NONE)
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")  # AND-05: sin aislamiento solo con opt-in explícito


def run(argv, tmp_path, timeout=30, stdin=None):
    return asyncio.run(commands.run_argv(argv, tmp_path, timeout, stdin))


def _vivo(pid):
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace")
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                                         # un zombi aún «existe»: se mira su estado
        return open(f"/proc/{pid}/stat", encoding="utf-8").read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


# N41-003 ──────────────────────────────────────────────────────────────────────────────────────────
def test_salida_enorme_no_se_acumula_en_memoria(tmp_path):
    n = 30_000_000
    tracemalloc.start()
    try:
        code, out, to = run([PY, "-c", f"import sys; sys.stdout.write('x' * {n})"], tmp_path)
        _, pico = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert code == 0 and not to and out.startswith("x" * 100) and "salida recortada" in out
    assert len(out) < commands.MAX_OUTPUT + 200
    assert pico < 6_000_000                                       # antes: ≥ 30 MB (communicate + decode)


def test_productor_infinito_se_corta_al_pasar_el_limite_sin_colgarse(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "DRAIN_LIMIT", 2_000_000)
    code, out, to = run([PY, "-c", "import sys\nwhile True: sys.stdout.write('y' * 65536)"], tmp_path, timeout=60)
    assert not to and "comando detenido" in out and code != 0


def test_utf8_no_se_corta_a_mitad_de_caracter_en_lo_visible(tmp_path):
    code, out, _ = run([PY, "-c", "import sys; sys.stdout.buffer.write('€'.encode() * 40000)"], tmp_path)
    assert code == 0 and "�" not in out and out.startswith("€" * 100) and "salida recortada" in out


def test_stdin_grande_con_salida_grande_no_provoca_interbloqueo(tmp_path):
    script = ("import sys\nsys.stdout.write('o' * 300000); sys.stdout.flush()\n"
              "d = sys.stdin.buffer.read(); sys.stdout.write(str(len(d)))")
    code, out, to = run([PY, "-c", script], tmp_path, timeout=30, stdin=b"i" * 400_000)
    assert code == 0 and not to and out.startswith("o" * 100)             # terminó (sin interbloqueo) y la salida llegó acotada


def test_stdin_llega_integro_al_hijo(tmp_path):
    code, out, _ = run([PY, "-X", "utf8", "-c", "import sys; print(sys.stdin.read().upper())"], tmp_path, stdin="hola ñ".encode())
    assert code == 0 and out.strip() == "HOLA Ñ"


def test_timeout_conserva_lo_leido_y_mata_el_arbol(tmp_path):
    code, out, to = run([PY, "-c", "import time,sys; print('antes', flush=True); time.sleep(30)"], tmp_path, timeout=1.5)
    assert to and code is None and "antes" in out


# N41-004 ──────────────────────────────────────────────────────────────────────────────────────────
def _appcontainer(monkeypatch):
    info = sandbox.SandboxInfo("appcontainer", True, "project", True, "minimal", "fake")
    monkeypatch.setattr(sandbox, "detect", lambda: info)
    llamadas = []
    from app.agent import winsandbox
    monkeypatch.setattr(winsandbox, "run_in_appcontainer", lambda *a, **k: llamadas.append(a) or (0, b"ok", False))
    return llamadas


def test_appcontainer_con_stdin_se_rechaza_sin_degradar_el_aislamiento(tmp_path, monkeypatch):
    llamadas = _appcontainer(monkeypatch)
    lanzados = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: lanzados.append(a))
    with pytest.raises(ToolError, match="stdin"):
        run(["cmd.exe", "/c", "exit"], tmp_path, stdin=b"{}")
    assert llamadas == [] and lanzados == []                    # ni AppContainer con la entrada perdida ni proceso sin aislar


def test_appcontainer_sin_stdin_sigue_funcionando(tmp_path, monkeypatch):
    llamadas = _appcontainer(monkeypatch)
    assert run(["cmd.exe"], tmp_path) == (0, "ok", False) and len(llamadas) == 1


def test_appcontainer_recorta_lo_que_devuelve_el_adaptador(tmp_path, monkeypatch):
    info = sandbox.SandboxInfo("appcontainer", True, "project", True, "minimal", "fake")
    monkeypatch.setattr(sandbox, "detect", lambda: info)
    from app.agent import winsandbox
    monkeypatch.setattr(winsandbox, "run_in_appcontainer", lambda *a, **k: (0, b"z" * 500_000, False))
    _, out, _ = run(["cmd.exe"], tmp_path)
    assert len(out) < commands.MAX_OUTPUT + 200 and "salida recortada" in out


def test_el_gancho_con_appcontainer_avisa_en_vez_de_ejecutarse_sin_entrada(tmp_path, monkeypatch):
    _appcontainer(monkeypatch)
    from app.agent.hooks import Hook, HookRunner
    hr = HookRunner([Hook("pre_tool", f"{PY} guard.py", "write_file")], tmp_path)
    r = asyncio.run(hr.run("pre_tool", "write_file", {"path": "a"}))
    assert not r.block and any("no pudo ejecutarse" in w and "stdin" in w for w in r.warnings)


def test_el_gancho_normal_recibe_el_json_por_stdin(tmp_path):
    guard = tmp_path / "eco.py"
    guard.write_text("import sys, json\nev = json.load(sys.stdin)\nprint(ev['tool']); sys.exit(2 if ev['args'].get('path') == 'x' else 0)\n")
    from app.agent.hooks import Hook, HookRunner
    hr = HookRunner([Hook("pre_tool", f"{PY} {guard}", "write_file")], tmp_path)
    r = asyncio.run(hr.run("pre_tool", "write_file", {"path": "x"}))
    assert r.block and "write_file" in r.message


# N41-005 ──────────────────────────────────────────────────────────────────────────────────────────
def _job_falso(monkeypatch, *, aplicado=True, falla_apply=False):
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("jobobject", True, "unrestricted", False, "unrestricted", "fake"))
    cerrados, matados, pids = [], [], []
    job = sandbox.JobHandle(1234)

    def apply(pid, **k):
        pids.append(pid)
        if falla_apply:
            raise OSError("fallo al crear el Job")
        return (job, None) if aplicado else (None, "SetInformationJobObject falló")
    monkeypatch.setattr(sandbox, "try_apply_job", apply)
    monkeypatch.setattr(sandbox, "close_job", lambda j, **k: cerrados.append(j))
    real_kill = commands.kill_tree
    monkeypatch.setattr(commands, "kill_tree", lambda p, j=None: matados.append(p.pid) or real_kill(p, None))
    return job, cerrados, matados, pids


def test_cancelar_mata_el_arbol_espera_y_cierra_el_job_una_vez_y_relanza(tmp_path, monkeypatch):
    job, cerrados, matados, pids = _job_falso(monkeypatch)

    async def escenario():
        t = asyncio.create_task(commands.run_argv([PY, "-c", "import time; time.sleep(60)"], tmp_path, 120))
        for _ in range(100):
            if pids:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(escenario())
    assert cerrados == [job] and len(matados) == 1 and not _vivo(pids[0])


def test_fallo_tras_el_spawn_mata_el_proceso_y_cierra_lo_suyo(tmp_path, monkeypatch):
    _, cerrados, matados, _ = _job_falso(monkeypatch, falla_apply=True)
    creados = []
    real = asyncio.create_subprocess_exec

    async def espia(*a, **k):
        p = await real(*a, **k)
        creados.append(p.pid)
        return p
    monkeypatch.setattr(asyncio, "create_subprocess_exec", espia)
    with pytest.raises(OSError, match="Job"):
        run([PY, "-c", "import time; time.sleep(60)"], tmp_path, timeout=120)
    assert len(matados) >= 1 and not _vivo(creados[0]) and cerrados == [None]


def test_el_job_se_cierra_una_vez_tambien_en_el_camino_normal_y_en_timeout(tmp_path, monkeypatch):
    job, cerrados, _, _ = _job_falso(monkeypatch)
    assert run([PY, "-c", "print(1)"], tmp_path)[0] == 0 and cerrados == [job]
    cerrados.clear()
    assert run([PY, "-c", "import time; time.sleep(30)"], tmp_path, timeout=1)[2] is True and cerrados == [job]


# N41-016 ──────────────────────────────────────────────────────────────────────────────────────────
def test_job_no_aplicado_se_informa_en_el_resultado(tmp_path, monkeypatch):
    _job_falso(monkeypatch, aplicado=False)
    code, out, _ = run([PY, "-c", "print('hecho')"], tmp_path)
    assert code == 0 and "hecho" in out and "sin esa contención" in out and "SetInformationJobObject" in out


def _kernel(**fallos):
    """kernel32 falso: cada llamada devuelve éxito salvo las indicadas en `fallos`."""
    k = SimpleNamespace()
    abiertos = set()

    def f(nombre, ok, crea=False):
        m = MagicMock(name=nombre)

        def _call(*a, **kw):
            if nombre in fallos:
                return fallos[nombre]
            if crea:
                abiertos.add(nombre)
                return 100 if nombre == "CreateJobObjectW" else 200
            return ok
        m.side_effect = _call
        return m
    k.CreateJobObjectW = f("CreateJobObjectW", 100, crea=True)
    k.OpenProcess = f("OpenProcess", 200, crea=True)
    k.SetInformationJobObject = f("SetInformationJobObject", 1)
    k.AssignProcessToJobObject = f("AssignProcessToJobObject", 1)
    k.CloseHandle = MagicMock(name="CloseHandle", return_value=1)
    return k


def _cerrados(k):
    return sorted(c.args[0].value for c in k.CloseHandle.call_args_list)


def test_job_ok_conserva_el_job_y_cierra_solo_el_handle_del_proceso():
    k = _kernel()
    job, motivo = sandbox.try_apply_job(4321, _kernel=k)
    assert isinstance(job, sandbox.JobHandle) and motivo is None
    assert _cerrados(k) == [200]                                   # solo OpenProcess; el Job se queda hasta close_job
    sandbox.close_job(job, _kernel=k)
    sandbox.close_job(job, _kernel=k)                              # idempotente
    assert _cerrados(k) == [100, 200]


@pytest.mark.parametrize("falla,esperado_cerrados", [("CreateJobObjectW", []), ("SetInformationJobObject", [100]),
                                                    ("OpenProcess", [100]), ("AssignProcessToJobObject", [100, 200])])
def test_cada_fallo_cierra_exactamente_lo_que_se_abrio(falla, esperado_cerrados):
    k = _kernel(**{falla: 0})
    job, motivo = sandbox.try_apply_job(4321, _kernel=k)
    assert job is None and motivo
    assert _cerrados(k) == esperado_cerrados                       # antes: OpenProcess/handle del proceso se filtraba


@pytest.mark.skipif(os.name == "nt", reason="en Windows metería a pytest en el Job, con su tope de memoria y procesos")
def test_apply_job_fuera_de_windows_sigue_devolviendo_none():
    assert sandbox.apply_job(os.getpid()) is None and sandbox.try_apply_job(os.getpid()) == (None, None)
    sandbox.close_job(None)
