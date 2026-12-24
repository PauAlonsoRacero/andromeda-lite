"""AppContainer de Windows para run_command (1.3). **Escrito de memoria de la API de Win32; NO se ha ejecutado en Windows.**

Qué intenta conseguir (y por qué se degrada solo si no funciona):
  · el comando corre como un proceso de AppContainer: sin acceso a tus archivos salvo la carpeta del proyecto (se le concede
    explícitamente con icacls; esa concesión queda en la carpeta hasta que se revoque), y SIN red (ni siquiera loopback);
  · además va dentro de un objeto Job (máx. procesos, memoria, se mata al cerrarlo), asignado con el proceso aún suspendido
    (sin la carrera del Job normal);
  · solo hereda el extremo de escritura del pipe de salida.
Limitaciones honestas: los programas instalados en tu carpeta de usuario (Python de usuario, nvm…) no son accesibles para un
AppContainer, así que muchos comandos fallarán; los de C:\\Windows y Program Files normalmente sí. `detect_works()` lo comprueba de
verdad al arrancar; si falla, sandbox.py usa solo el Job.

La lógica va separada de ctypes (`run_in_appcontainer(..., api=)`) para probarla con una API falsa en Linux; eso comprueba el
ORDEN de las llamadas y que no se filtren manejadores, no que la ABI de Windows sea correcta.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import json
import os
import subprocess
import threading
from pathlib import Path

PROFILE = "Andromeda.RunCommand"
EXTENDED_STARTUPINFO_PRESENT, CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT, CREATE_NO_WINDOW = 0x80000, 0x4, 0x400, 0x08000000
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020009, 0x00020002
STARTF_USESTDHANDLES = 0x100
HRESULT_ALREADY_EXISTS = 0x800700B7
MAX_OUTPUT_BYTES = 1_000_000
ENV_DROP = ("TEMP", "TMP", "HOME", "USERPROFILE")


def struct_sizes_x64() -> dict[str, int]:
    """Tamaños que Windows espera en 64 bits (para la prueba unitaria)."""
    S = _structs()
    import ctypes as C
    return {k: C.sizeof(v) for k, v in S.items()}


def _structs():
    import ctypes as C
    from ctypes import wintypes as W  # noqa: F401  (HANDLE/LPWSTR son punteros: iguales en todas las plataformas)

    class SECURITY_CAPABILITIES(C.Structure):
        _fields_ = [("AppContainerSid", C.c_void_p), ("Capabilities", C.c_void_p), ("CapabilityCount", C.c_uint32), ("Reserved", C.c_uint32)]

    class SECURITY_ATTRIBUTES(C.Structure):
        _fields_ = [("nLength", C.c_uint32), ("lpSecurityDescriptor", C.c_void_p), ("bInheritHandle", C.c_int32)]

    class STARTUPINFOW(C.Structure):
        _fields_ = [("cb", C.c_uint32), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                    ("dwX", C.c_uint32), ("dwY", C.c_uint32), ("dwXSize", C.c_uint32), ("dwYSize", C.c_uint32),
                    ("dwXCountChars", C.c_uint32), ("dwYCountChars", C.c_uint32), ("dwFillAttribute", C.c_uint32),
                    ("dwFlags", C.c_uint32), ("wShowWindow", C.c_uint16), ("cbReserved2", C.c_uint16), ("lpReserved2", C.c_void_p),
                    ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE)]

    class STARTUPINFOEXW(C.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", C.c_void_p)]

    class PROCESS_INFORMATION(C.Structure):
        _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", C.c_uint32), ("dwThreadId", C.c_uint32)]
    return {"SECURITY_CAPABILITIES": SECURITY_CAPABILITIES, "SECURITY_ATTRIBUTES": SECURITY_ATTRIBUTES, "STARTUPINFOW": STARTUPINFOW,
            "STARTUPINFOEXW": STARTUPINFOEXW, "PROCESS_INFORMATION": PROCESS_INFORMATION}


def command_line(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv)


def env_block(env: dict[str, str], temp: str) -> str:
    """Bloque de entorno Unicode: pares clave=valor separados por NUL y doble NUL final."""
    e = {k: v for k, v in env.items() if k.upper() not in ENV_DROP}
    e["TEMP"] = e["TMP"] = temp
    return "".join(f"{k}={v}\0" for k, v in sorted(e.items())) + "\0"


def grant_args(path: str, sid: str) -> list[str]:
    """icacls sin shell: concede control total sobre la carpeta (y lo que contenga) al AppContainer."""
    return ["icacls", path, "/grant", f"*{sid}:(OI)(CI)F", "/C", "/Q"]


def revoke_args(path: str, sid: str) -> list[str]:
    return ["icacls", path, "/remove", f"*{sid}", "/C", "/Q"]


def _state_file() -> Path:
    base = str(_paths.data_dir())
    return Path(base) / "appcontainer_grants.json"


def granted_dirs() -> list[str]:
    try:
        return list(json.loads(_state_file().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def _remember(path: str) -> None:
    ds = granted_dirs()
    if path not in ds:
        f = _state_file()
        from app.platform_support.fsutil import atomic_write_json  # CORE-04
        atomic_write_json(f, ds + [path])


def run_in_appcontainer(argv: list[str], cwd: str, timeout: float, env: dict[str, str], *, api=None) -> tuple[int | None, bytes, bool]:
    """(código, salida, expiró). Lanza OSError si algo del montaje falla (el llamador degrada al Job)."""
    api = api or RealApi()
    cwd = os.path.abspath(cwd)
    sid_ptr, sid_str = api.ensure_profile(PROFILE)
    handles: list = []
    job = None
    try:
        if cwd not in granted_dirs():
            api.grant(cwd, sid_str)
            _remember(cwd)
        temp = os.path.join(cwd, ".andromeda-tmp")
        os.makedirs(temp, exist_ok=True)
        rd, wr = api.create_pipe()
        handles += [rd, wr]
        proc, thread, _pid = api.spawn(command_line(argv), cwd, env_block(env, temp), sid_ptr, wr,
                                       EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW)
        handles += [proc, thread]
        api.close(wr); handles.remove(wr)                       # nuestra copia del extremo de escritura: si no, nunca habría EOF
        job = api.assign_job(proc)                               # con el proceso aún suspendido: sin carrera
        if job is None:
            api.terminate(proc)
            raise OSError("no se pudo asignar el proceso a un Job")
        api.resume(thread)
        chunks: list[bytes] = []
        total = [0]

        def leer():
            while True:
                b = api.read(rd, 65536)
                if not b:
                    return
                if total[0] < MAX_OUTPUT_BYTES:
                    chunks.append(b[:MAX_OUTPUT_BYTES - total[0]])
                total[0] += len(b)
        t = threading.Thread(target=leer, daemon=True)
        t.start()
        exited = api.wait(proc, int(timeout * 1000))
        if not exited:
            api.terminate(proc)
        code = api.exit_code(proc) if exited else None
        api.close_job(job); job = None                          # KILL_ON_JOB_CLOSE: caen también los descendientes
        t.join(5)
        return code, b"".join(chunks), not exited
    finally:
        if job is not None:
            api.close_job(job)
        for h in handles:
            api.close(h)
        api.free_sid(sid_ptr)


def detect_works(api=None) -> bool:
    """Prueba real: un `cmd /c exit 0` dentro del AppContainer, en una carpeta temporal. Falso ante cualquier fallo."""
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as d:
            code, _out, to = run_in_appcontainer(["cmd.exe", "/c", "exit", "0"], d, 8.0, {"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows")}, api=api)
        return code == 0 and not to
    except Exception:                                           # noqa: BLE001
        return False


def revoke_all(api=None) -> list[str]:
    """Quita la concesión del AppContainer de las carpetas donde se dio. Devuelve las carpetas tratadas."""
    api = api or RealApi()
    sid_ptr, sid_str = api.ensure_profile(PROFILE)
    hechas = []
    try:
        for d in granted_dirs():
            try:
                api.revoke(d, sid_str)
                hechas.append(d)
            except OSError:
                pass
        _state_file().write_text("[]", encoding="utf-8") if _state_file().parent.exists() else None
    finally:
        api.free_sid(sid_ptr)
    return hechas


class RealApi:
    """Envoltorio ctypes. Solo se instancia en Windows."""

    def __init__(self):
        import ctypes as C
        from ctypes import wintypes as W
        if os.name != "nt":
            raise OSError("solo Windows")
        self.C, self.W = C, W
        self.k32 = C.WinDLL("kernel32", use_last_error=True)
        self.ue = C.WinDLL("userenv", use_last_error=True)
        self.adv = C.WinDLL("advapi32", use_last_error=True)
        self.S = _structs()
        k, a = self.k32, self.adv
        k.CreateProcessW.argtypes = [W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.c_void_p, C.c_void_p]
        k.CreateProcessW.restype = W.BOOL
        k.ReadFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
        k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        k.WaitForSingleObject.restype = W.DWORD
        k.CloseHandle.argtypes = [W.HANDLE]
        a.ConvertSidToStringSidW.argtypes = [C.c_void_p, C.POINTER(W.LPWSTR)]
        a.FreeSid.argtypes = [C.c_void_p]
        self.ue.CreateAppContainerProfile.argtypes = [W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD, C.POINTER(C.c_void_p)]
        self.ue.CreateAppContainerProfile.restype = C.c_long
        self.ue.DeriveAppContainerSidFromAppContainerName.argtypes = [W.LPCWSTR, C.POINTER(C.c_void_p)]
        self.ue.DeriveAppContainerSidFromAppContainerName.restype = C.c_long

    def _err(self, what: str):
        raise OSError(f"{what} falló (error {self.C.get_last_error()})")

    def ensure_profile(self, name):
        C = self.C
        sid = C.c_void_p()
        hr = self.ue.CreateAppContainerProfile(name, "Andromeda run_command", "Aislamiento de comandos de Andromeda", None, 0, C.byref(sid))
        if (hr & 0xFFFFFFFF) == HRESULT_ALREADY_EXISTS:
            hr = self.ue.DeriveAppContainerSidFromAppContainerName(name, C.byref(sid))
        if hr != 0:
            raise OSError(f"AppContainer no disponible (HRESULT {hr & 0xFFFFFFFF:#x})")
        s = self.W.LPWSTR()
        if not self.adv.ConvertSidToStringSidW(sid, C.byref(s)):
            self._err("ConvertSidToStringSid")
        txt = s.value
        self.k32.LocalFree(s)
        return sid, txt

    def free_sid(self, sid):
        if sid:
            self.adv.FreeSid(sid)

    def grant(self, path, sid_str):
        r = subprocess.run(grant_args(path, sid_str), capture_output=True, timeout=60)
        if r.returncode != 0:
            raise OSError("icacls no pudo conceder acceso a la carpeta")

    def revoke(self, path, sid_str):
        r = subprocess.run(revoke_args(path, sid_str), capture_output=True, timeout=60)
        if r.returncode != 0:
            raise OSError("icacls no pudo revocar")

    def create_pipe(self):
        C, W = self.C, self.W
        r, w = W.HANDLE(), W.HANDLE()
        sa = self.S["SECURITY_ATTRIBUTES"](C.sizeof(self.S["SECURITY_ATTRIBUTES"]), None, True)
        if not self.k32.CreatePipe(C.byref(r), C.byref(w), C.byref(sa), 0):
            self._err("CreatePipe")
        self.k32.SetHandleInformation(r, 1, 0)                 # el extremo de lectura NO se hereda
        return r.value, w.value

    def spawn(self, cmdline, cwd, env, sid, wr, flags):
        C, W, S = self.C, self.W, self.S
        k = self.k32
        size = C.c_size_t(0)
        k.InitializeProcThreadAttributeList(None, 2, 0, C.byref(size))
        buf = C.create_string_buffer(size.value)
        lst = C.cast(buf, C.c_void_p)
        if not k.InitializeProcThreadAttributeList(lst, 2, 0, C.byref(size)):
            self._err("InitializeProcThreadAttributeList")
        try:
            sc = S["SECURITY_CAPABILITIES"](sid, None, 0, 0)
            if not k.UpdateProcThreadAttribute(lst, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, C.byref(sc), C.sizeof(sc), None, None):
                self._err("UpdateProcThreadAttribute(SECURITY_CAPABILITIES)")
            hl = (W.HANDLE * 1)(wr)
            if not k.UpdateProcThreadAttribute(lst, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, hl, C.sizeof(hl), None, None):
                self._err("UpdateProcThreadAttribute(HANDLE_LIST)")
            si = S["STARTUPINFOEXW"]()
            si.StartupInfo.cb = C.sizeof(si)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdOutput = si.StartupInfo.hStdError = wr
            si.lpAttributeList = lst
            pi = S["PROCESS_INFORMATION"]()
            envbuf = C.create_unicode_buffer(env, len(env))
            cmd = C.create_unicode_buffer(cmdline)
            if not k.CreateProcessW(None, cmd, None, None, True, flags, envbuf, cwd, C.byref(si), C.byref(pi)):
                self._err("CreateProcessW")
            return pi.hProcess, pi.hThread, pi.dwProcessId
        finally:
            k.DeleteProcThreadAttributeList(lst)

    def assign_job(self, proc):
        from app.execution import sandbox
        C, W = self.C, self.W
        _, EXT, UI = sandbox._job_structs()
        k = self.k32
        k.CreateJobObjectW.restype = W.HANDLE
        job = k.CreateJobObjectW(None, None)
        if not job:
            return None
        ext = EXT()
        ext.BasicLimitInformation.LimitFlags = sandbox.job_limit_flags()
        ext.BasicLimitInformation.ActiveProcessLimit = sandbox.JOB_PROCESS_LIMIT
        ext.ProcessMemoryLimit = sandbox.JOB_MEMORY_LIMIT
        ui = UI(sandbox._UI_ALL)
        if not (k.SetInformationJobObject(W.HANDLE(job), sandbox._JOB_EXT_CLASS, C.byref(ext), C.sizeof(ext))
                and k.SetInformationJobObject(W.HANDLE(job), sandbox._JOB_UI_CLASS, C.byref(ui), C.sizeof(ui))
                and k.AssignProcessToJobObject(W.HANDLE(job), W.HANDLE(proc))):
            k.CloseHandle(W.HANDLE(job))
            return None
        return job

    def close_job(self, job):
        self.k32.CloseHandle(self.W.HANDLE(job))

    def resume(self, thread):
        if self.k32.ResumeThread(self.W.HANDLE(thread)) == 0xFFFFFFFF:
            self._err("ResumeThread")

    def read(self, h, n):
        C, W = self.C, self.W
        buf, got = C.create_string_buffer(n), W.DWORD(0)
        if not self.k32.ReadFile(W.HANDLE(h), buf, n, C.byref(got), None) or got.value == 0:
            return b""
        return buf.raw[:got.value]

    def wait(self, proc, ms):
        return self.k32.WaitForSingleObject(self.W.HANDLE(proc), ms) == 0

    def exit_code(self, proc):
        c = self.W.DWORD(0)
        self.k32.GetExitCodeProcess(self.W.HANDLE(proc), self.C.byref(c))
        return c.value

    def terminate(self, proc):
        self.k32.TerminateProcess(self.W.HANDLE(proc), 1)

    def close(self, h):
        if h:
            self.k32.CloseHandle(self.W.HANDLE(h))
