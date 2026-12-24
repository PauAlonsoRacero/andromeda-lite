"""core/model_pulls.py — Registro de descargas de modelos de Ollama (MOD-01).

- Una descarga por modelo: pedir otra vez el mismo modelo mientras baja devuelve la que ya está en marcha (sin duplicados).
- Cancelar corta la petición HTTP a Ollama (la tarea se cancela y httpx cierra la conexión): Ollama detiene la descarga.
  Lo ya bajado queda en la caché de Ollama, que lo reanuda si se vuelve a pedir; el trabajo queda MARCADO como
  `cancelled` con esa nota, nunca como si hubiera terminado.
- Velocidad (media de los últimos segundos) y tiempo restante estimado.
- Errores con clave traducible (`error_key`), no el texto interno de la excepción.
- Cada descarga pasa por `netpolicy.guard`: respeta «Sin red» y queda en el panel de conexiones.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass, field, fields

TERMINAL = ("done", "error", "cancelled")

# SEC (2-dic, decisión de empresa): `ollama pull` acepta cualquier registro (`host/ruta:etiqueta`), y un modelo es código en el
# sentido de que decide qué hace la app con las herramientas. Se admiten solo nombres de la biblioteca de Ollama
# (`qwen3:8b`, `usuario/modelo:etiqueta`) y de los dos registros públicos conocidos (Ollama y Hugging Face GGUF).
# Cualquier otro host, URL, esquema, `@digest`, `..` o separador raro se rechaza antes de llegar a Ollama.
_PULL_HOSTS = frozenset({"hf.co", "huggingface.co", "registry.ollama.ai", "ollama.com"})
_PULL_SEG = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
_PULL_RE = re.compile(rf"^{_PULL_SEG}(?:/{_PULL_SEG}){{0,3}}(?::[A-Za-z0-9][A-Za-z0-9._-]{{0,63}})?$")


def is_valid_pull_name(name: object) -> bool:
    """True si `name` es un nombre de modelo descargable con seguridad (ver `_PULL_HOSTS`)."""
    if not isinstance(name, str) or not name or len(name) > 200 or not name.isascii() or ".." in name:
        return False
    if not _PULL_RE.fullmatch(name):
        return False
    if "/" in name:
        primero = name.split("/", 1)[0].lower()
        if ("." in primero or ":" in primero) and primero not in _PULL_HOSTS:
            return False                                       # `host.tld/…`: registro propio, no admitido
    return True


@dataclass
class PullJob:
    id: str
    model: str
    status: str = "starting"            # starting | downloading | verifying | done | error | cancelled
    pct: float = 0.0
    done_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    eta_s: float | None = None
    error_key: str = ""
    note: str = ""
    started: float = field(default_factory=time.time)
    finished: float | None = None
    _samples: list = field(default_factory=list, repr=False)
    _task: object = field(default=None, repr=False)

    def public(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}
        d["total_mb"], d["done_mb"] = round(self.total_bytes / 2**20), round(self.done_bytes / 2**20)
        return d


_jobs: dict[str, PullJob] = {}
_MAX_JOBS = 50


def _error_key(exc: BaseException | str) -> str:
    t = str(exc).lower()
    if "no space" in t or "disk full" in t:
        return "err.pull_disk_full"
    if "file does not exist" in t or "not found" in t or "manifest" in t:
        return "err.pull_not_found"
    if "connect" in t or "refused" in t or "unreachable" in t:
        return "err.pull_ollama_unreachable"
    if "sin red" in t or "offline" in t:
        return "err.offline_mode"
    return "err.pull_failed"


def _update_speed(job: PullJob, now: float) -> None:
    job._samples.append((now, job.done_bytes))
    job._samples = [s for s in job._samples if now - s[0] <= 5.0]
    if len(job._samples) >= 2:
        (t0, b0), (t1, b1) = job._samples[0], job._samples[-1]
        job.speed_bps = max(0.0, (b1 - b0) / (t1 - t0)) if t1 > t0 else job.speed_bps
    if job.speed_bps > 0 and job.total_bytes:
        job.eta_s = round(max(0, job.total_bytes - job.done_bytes) / job.speed_bps, 1)


def by_model(model: str) -> PullJob | None:
    for j in reversed(list(_jobs.values())):
        if j.model == model:
            return j
    return None


def active() -> list[PullJob]:
    return [j for j in _jobs.values() if j.status not in TERMINAL]


def listing() -> list[dict]:
    return [j.public() for j in sorted(_jobs.values(), key=lambda j: j.started, reverse=True)]


async def _run(job: PullJob, base_url: str, on_success=None, client_factory=None) -> None:
    import httpx
    layers: dict[str, tuple[int, int]] = {}
    try:
        from app.security.netpolicy import policy
        policy.guard("descarga de modelo", "https://registry.ollama.ai", job.model)
        factory = client_factory or (lambda: httpx.AsyncClient(timeout=httpx.Timeout(None, connect=15.0), trust_env=False))
        async with factory() as client:
            async with client.stream("POST", f"{base_url}/api/pull", json={"name": job.model}) as resp:
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    status = d.get("status", "")
                    if d.get("digest") and d.get("total"):
                        layers[d["digest"]] = (int(d.get("completed") or 0), int(d["total"]))
                    job.done_bytes = sum(c for c, _ in layers.values())
                    job.total_bytes = sum(t for _, t in layers.values())
                    job.pct = round(job.done_bytes / job.total_bytes * 100, 1) if job.total_bytes else 0.0
                    job.status = "verifying" if status.startswith(("verifying", "writing")) else "downloading"
                    _update_speed(job, time.time())
                    if status == "success":
                        job.pct, job.status, job.eta_s = 100.0, "done", 0.0
        if job.status != "done":
            raise RuntimeError("la descarga terminó sin confirmación de Ollama")
        if on_success is not None:
            r = on_success()
            if asyncio.iscoroutine(r):
                await r
    except asyncio.CancelledError:
        job.status = "cancelled"
        job.note = "Cancelada. Ollama conserva lo ya descargado y lo reanuda si vuelves a pedir este modelo."
        raise
    except Exception as exc:                                  # noqa: BLE001
        job.status, job.error_key = "error", _error_key(exc)
        import logging
        logging.getLogger("andromeda.pulls").warning(f"descarga de {job.model} falló: {type(exc).__name__}")
    finally:
        job.finished = time.time()
        job.speed_bps = 0.0 if job.status in TERMINAL else job.speed_bps


def start(model: str, base_url: str, *, on_success=None, client_factory=None) -> tuple[PullJob, bool]:
    """Devuelve (trabajo, nuevo). Si ya hay una descarga en curso de ese modelo, se devuelve esa (nuevo=False)."""
    if not is_valid_pull_name(model):
        raise ValueError("nombre de modelo no admitido")
    actual = by_model(model)
    if actual is not None and actual.status not in TERMINAL:
        return actual, False
    if len(_jobs) >= _MAX_JOBS:                                # la historia no crece sin límite
        for k in [k for k, j in sorted(_jobs.items(), key=lambda kv: kv[1].started) if j.status in TERMINAL][:10]:
            _jobs.pop(k, None)
    job = PullJob(id=uuid.uuid4().hex[:12], model=model)
    _jobs[job.id] = job
    from app.core.background import spawn
    job._task = spawn(_run(job, base_url, on_success, client_factory), name=f"pull-{model}")
    return job, True


def cancel(job_id: str) -> bool:
    job = _jobs.get(job_id)
    if job is None or job.status in TERMINAL:
        return False
    t = job._task
    if t is not None and not t.done():
        t.cancel()
    else:
        job.status = "cancelled"
    return True
