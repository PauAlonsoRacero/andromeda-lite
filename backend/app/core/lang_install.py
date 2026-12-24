"""lang_install.py — instalación de intérpretes con progreso real (para el menú de lenguajes de Codex).

El instalador de cada sistema cuenta lo que hace de formas distintas, y eso es lo único que se puede medir de verdad:
  · apt-get: con `-o APT::Status-Fd=1` emite `dlstatus:` y `pmstatus:` con el porcentaje exacto.
  · winget y brew: imprimen barras con «NN %» mientras descargan; se lee ese porcentaje.
Si un instalador no da porcentaje (por ejemplo al desempaquetar), `pct` conserva el último valor y `exact` pasa a False: la interfaz
muestra entonces una barra indeterminada en vez de inventar una cifra.

Aquí no hay llamadas de red propias: se ejecuta el gestor de paquetes que ya trae el sistema, solo si el usuario pulsa «instalar».
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field

_PCT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s?%")
_APT_DL = re.compile(r"^dlstatus:[^:]*:(\d{1,3}(?:\.\d+)?):")
_APT_PM = re.compile(r"^pmstatus:[^:]*:(\d{1,3}(?:\.\d+)?):")
_SPLIT = re.compile(r"[\r\n]+")


def parse_progress(line: str, pm: str) -> dict | None:
    """Una línea del instalador → {'pct': 0..100, 'stage': 'download'|'install'} o None si no trae porcentaje."""
    s = line.strip()
    if not s:
        return None
    if pm == "apt":
        m = _APT_DL.match(s)
        if m:
            return {"pct": min(50.0, float(m.group(1)) / 2), "stage": "download"}
        m = _APT_PM.match(s)
        if m:
            return {"pct": 50.0 + min(50.0, float(m.group(1)) / 2), "stage": "install"}
        return None
    m = _PCT.search(s)
    if not m:
        return None
    pct = float(m.group(1).replace(",", "."))
    if not 0 <= pct <= 100:
        return None
    low = s.lower()
    stage = "install" if ("install" in low and "download" not in low) else "download"
    return {"pct": pct, "stage": stage}


def build_command(pm: str, pkg: str) -> list[str]:
    """Orden de instalación no interactiva. Solo winget y brew: Andromeda NUNCA usa sudo (con apt se le da el comando al usuario)."""
    if pm == "winget":
        return ["winget", "install", "-e", "--id", pkg, "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
    if pm == "brew":
        return ["brew", "install", pkg]
    raise ValueError(f"gestor de paquetes sin instalación automática: {pm}")


@dataclass
class InstallJob:
    id: str
    language: str
    pm: str
    status: str = "running"            # running | done | error | cancelled
    stage: str = "start"               # start | download | install | verify | done
    pct: float = 0.0
    exact: bool = False                # ¿el instalador ha dado al menos un porcentaje real?
    lines: list[str] = field(default_factory=list)
    message: str = ""
    available_now: bool = False
    needs_restart: bool = False
    path: str | None = None
    url: str = ""
    started: float = field(default_factory=time.monotonic)
    proc: object = None
    exit_code: int | None = None

    def public(self) -> dict:
        return {"id": self.id, "language": self.language, "package_manager": self.pm, "status": self.status, "stage": self.stage,
                "pct": round(self.pct, 1), "exact": self.exact, "lines": self.lines[-6:], "message": self.message,
                "available_now": self.available_now, "needs_restart": self.needs_restart, "path": self.path, "url": self.url,
                "elapsed_s": round(time.monotonic() - self.started, 1)}


JOBS: dict[str, InstallJob] = {}
TASKS: set = set()
_MAX_JOBS = 20


def new_job(language: str, pm: str, url: str) -> InstallJob:
    for old in [j for j in JOBS.values() if j.status != "running"][:max(0, len(JOBS) - _MAX_JOBS + 1)]:
        JOBS.pop(old.id, None)
    j = InstallJob(id=uuid.uuid4().hex[:12], language=language, pm=pm, url=url)
    JOBS[j.id] = j
    return j


def running_for(language: str) -> InstallJob | None:
    return next((j for j in JOBS.values() if j.language == language and j.status == "running"), None)


def _sanea(line: str) -> str:
    try:
        from app.security.log_redaction import sanitize
        return sanitize(line)
    except Exception:                                              # noqa: BLE001
        return line


def feed(job: InstallJob, chunk: str) -> None:
    """Procesa un trozo de salida: guarda las últimas líneas y avanza el porcentaje sin retroceder."""
    for line in _SPLIT.split(chunk):
        line = line.strip()
        if not line:
            continue
        if not parse_progress(line, job.pm):                       # las líneas de barra no aportan texto legible
            job.lines.append(_sanea(line)[:200])                    # SEC-02 paso 5: registro saneado (claves y rutas de usuario)
            del job.lines[:-30]
        p = parse_progress(line, job.pm)
        if p:
            job.exact = True
            job.stage = p["stage"]
            job.pct = min(99.0, max(job.pct, p["pct"] if job.pm == "apt" else (p["pct"] * 0.9 if p["stage"] == "download" else 90 + p["pct"] / 10)))


async def run_job(job: InstallJob, cmd: list[str], *, timeout: float = 900.0, popen=None) -> None:
    """Ejecuta el instalador leyendo su salida a medida que llega. No lanza: el resultado queda en el trabajo."""
    from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
    try:
        spawn = popen or asyncio.create_subprocess_exec
        from app.platform_support.env import build_child_env
        proc = await spawn(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                           creationflags=NO_WINDOW_FLAGS, startupinfo=no_window_startupinfo(),
                           env=build_child_env("lang_install", network=True))       # P51: sin claves del padre
        job.proc = proc
        job.stage = "download"
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                proc.kill()
                job.status, job.message = "error", "timeout"
                return
            chunk = await asyncio.wait_for(proc.stdout.read(512), timeout=left)
            if not chunk:
                break
            feed(job, chunk.decode("utf-8", "replace"))
        code = await proc.wait()
        text = "\n".join(job.lines).lower()
        ok = code == 0 or (job.pm == "winget" and "already installed" in text) or (job.pm == "winget" and "ya est" in text)
        if job.status == "cancelled":
            return
        job.exit_code = code
        job.status = "done" if ok else "error"
        if not ok:
            job.message = "sudo" if (job.pm == "apt" and ("password" in text or "contraseña" in text or "sudo" in text)) else "failed"
    except asyncio.CancelledError:
        job.status = "cancelled"
        raise
    except Exception as e:                                         # noqa: BLE001
        job.status, job.message = "error", str(e)[:200]


def cancel(job: InstallJob) -> bool:
    if job.status != "running":
        return False
    job.status = "cancelled"
    try:
        job.proc.kill()                                            # type: ignore[union-attr]
    except Exception:                                              # noqa: BLE001
        pass
    return True
