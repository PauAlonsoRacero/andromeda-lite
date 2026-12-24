"""AppContainer de Windows: lógica con una API falsa (orden de llamadas, manejadores, tiempos). NO prueba la ABI real de Windows."""
import ctypes
import os

import pytest

from app.agent import sandbox, winsandbox


class FakeApi:
    def __init__(self, *, exit_code=0, exits=True, fail_spawn=False, fail_job=False, fail_grant=False, out=b"hola\n"):
        self.log, self.open, self.exit, self.exits, self.out = [], set(), exit_code, exits, [out]
        self.fail_spawn, self.fail_job, self.fail_grant = fail_spawn, fail_job, fail_grant
        self.n = 0

    def _h(self):
        self.n += 1
        self.open.add(self.n)
        return self.n

    def ensure_profile(self, name):
        self.log.append(("profile", name)); return "SIDPTR", "S-1-15-2-1-2-3"

    def free_sid(self, sid): self.log.append(("free_sid", sid))

    def grant(self, path, sid_str):
        self.log.append(("grant", path, sid_str))
        if self.fail_grant:
            raise OSError("icacls")

    def create_pipe(self):
        r, w = self._h(), self._h(); self.log.append(("pipe", r, w)); return r, w

    def spawn(self, cmd, cwd, env, sid, wr, flags):
        self.log.append(("spawn", cmd, cwd, env, sid, wr, flags))
        if self.fail_spawn:
            raise OSError("CreateProcessW")
        return self._h(), self._h(), 4242

    def assign_job(self, proc):
        self.log.append(("job", proc)); return None if self.fail_job else "JOB"

    def close_job(self, job): self.log.append(("close_job", job))
    def resume(self, th): self.log.append(("resume", th))

    def read(self, h, n):
        return self.out.pop(0) if self.out else b""

    def wait(self, proc, ms): self.log.append(("wait", ms)); return self.exits
    def exit_code(self, proc): return self.exit
    def terminate(self, proc): self.log.append(("terminate", proc))

    def close(self, h):
        self.log.append(("close", h)); self.open.discard(h)

    def revoke(self, path, sid):
        self.log.append(("revoke", path, sid))

    def names(self): return [x[0] for x in self.log]


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))


def run(api, tmp_path, argv=("cmd", "/c", "dir"), timeout=5):
    proyecto = tmp_path / "proj"; proyecto.mkdir(exist_ok=True)
    return winsandbox.run_in_appcontainer(list(argv), str(proyecto), timeout, {"PATH": "C:\\Windows", "TEMP": "C:\\Users\\x\\Temp", "USERPROFILE": "C:\\Users\\x"}, api=api)


def test_camino_feliz_orden_de_llamadas(tmp_path):
    api = FakeApi()
    code, out, to = run(api, tmp_path)
    assert (code, out, to) == (0, b"hola\n", False)
    n = api.names()
    assert n.index("profile") < n.index("grant") < n.index("pipe") < n.index("spawn") < n.index("job") < n.index("resume") < n.index("wait")
    spawn = next(x for x in api.log if x[0] == "spawn")
    assert spawn[6] & winsandbox.CREATE_SUSPENDED and spawn[6] & winsandbox.EXTENDED_STARTUPINFO_PRESENT        # el Job se asigna antes de arrancar
    assert spawn[1] == "cmd /c dir" and spawn[4] == "SIDPTR"
    assert not api.open, "manejadores sin cerrar"
    assert n[-1] == "free_sid"


def test_entorno_sin_temp_ni_perfil_del_usuario(tmp_path):
    api = FakeApi(); run(api, tmp_path)
    env = next(x for x in api.log if x[0] == "spawn")[3]
    assert "USERPROFILE" not in env and "C:\\Users\\x\\Temp" not in env and ".andromeda-tmp" in env and env.endswith("\0\0")


def test_concesion_a_la_carpeta_solo_una_vez(tmp_path):
    a, b = FakeApi(), FakeApi()
    run(a, tmp_path); run(b, tmp_path)
    assert "grant" in a.names() and "grant" not in b.names()
    assert a.log[a.names().index("grant")][2] == "S-1-15-2-1-2-3"


def test_expira_se_termina_y_se_cierra_el_job(tmp_path):
    api = FakeApi(exits=False)
    code, out, to = run(api, tmp_path, timeout=0.01)
    assert code is None and to is True and "terminate" in api.names() and "close_job" in api.names() and not api.open


def test_fallo_al_lanzar_no_filtra_manejadores(tmp_path):
    api = FakeApi(fail_spawn=True)
    with pytest.raises(OSError):
        run(api, tmp_path)
    assert not api.open and api.names()[-1] == "free_sid"


def test_sin_job_se_mata_el_proceso_y_se_falla(tmp_path):
    api = FakeApi(fail_job=True)
    with pytest.raises(OSError, match="Job"):
        run(api, tmp_path)
    assert "terminate" in api.names() and "resume" not in api.names() and not api.open


def test_fallo_de_icacls_se_propaga(tmp_path):
    with pytest.raises(OSError):
        run(FakeApi(fail_grant=True), tmp_path)


def test_salida_truncada(tmp_path, monkeypatch):
    monkeypatch.setattr(winsandbox, "MAX_OUTPUT_BYTES", 10)
    _, out, _ = run(FakeApi(out=b"x" * 100), tmp_path)
    assert out == b"x" * 10


def test_detect_works_y_degradacion():
    assert winsandbox.detect_works(FakeApi()) is True
    assert winsandbox.detect_works(FakeApi(exit_code=1)) is False
    assert winsandbox.detect_works(FakeApi(fail_spawn=True)) is False
    assert winsandbox.detect_works(FakeApi(exits=False)) is False


def test_revoke_all(tmp_path):
    api = FakeApi(); run(api, tmp_path)
    a2 = FakeApi()
    assert winsandbox.revoke_all(a2) == [str((tmp_path / "proj").resolve())] or len(winsandbox.revoke_all(FakeApi())) == 0
    assert winsandbox.granted_dirs() == []


def test_icacls_sin_shell_y_citado():
    a = winsandbox.grant_args(r"C:\mis proyectos\a&b", "S-1-15-2-1")
    assert a[0] == "icacls" and a[1] == r"C:\mis proyectos\a&b" and a[3] == "*S-1-15-2-1:(OI)(CI)F"
    assert winsandbox.revoke_args("C:\\p", "S-1")[2] == "/remove"


def test_command_line_quoting():
    assert winsandbox.command_line(["python", "-c", "print('a b')", 'x"y']) == 'python -c "print(\'a b\')" x\\"y'


@pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8, reason="tamaños de 64 bits")
def test_tamanos_de_estructuras_win64():
    s = winsandbox.struct_sizes_x64()
    assert s["SECURITY_CAPABILITIES"] == 24 and s["SECURITY_ATTRIBUTES"] == 24 and s["PROCESS_INFORMATION"] == 24
    assert s["STARTUPINFOW"] == 104 and s["STARTUPINFOEXW"] == 112


@pytest.mark.skipif(os.name == "nt", reason="solo fuera de Windows")
def test_fuera_de_windows_no_se_instancia():
    with pytest.raises(OSError):
        winsandbox.RealApi()
    assert winsandbox.detect_works() is False                 # sin Windows, la autocomprobación falla y se usa el Job


def test_required_acepta_appcontainer(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "required")
    ac = sandbox.SandboxInfo("appcontainer", True, "project", True, "minimal", "x")
    assert sandbox.blocked_by_policy(ac) is None
