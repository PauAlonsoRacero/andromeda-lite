"""media/image_gen.py — generación de imágenes con un ejecutable EXTERNO (maestro 1.2 §9.5).

`ImageBackend` lanza un proceso aparte (p. ej. `stable-diffusion.cpp`, licencia MIT): nunca se enlaza ni se empaqueta, y los pesos del
modelo no vienen con Andromeda (los descarga/pone el usuario, viendo su licencia). Todo es local: no hay llamadas de red.

· Cola con UN solo trabajo a la vez (la GPU es una): los demás esperan y se pueden cancelar antes o durante la ejecución.
· La semilla se guarda en un archivo hermano `.json` para poder repetir o variar el resultado.
· El PNG lleva metadatos «generado por IA» (fragmento tEXt, sin dependencias).
· Sin ejecutable o sin modelo: error claro y accionable, nunca un fallo mudo.
· El prompt se pasa como UN argumento (sin shell); tamaño, pasos y semilla se validan.

NO VERIFICADO contra `stable-diffusion.cpp` real: la forma de la orden (`-m -p -o -W -H --seed --steps`) sigue su CLI según la documentación
leída, pero la CLI puede variar entre versiones; se puede cambiar con `args_template` en la configuración. Los tests usan un ejecutable falso.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import struct
import subprocess
import threading
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MAX_SIDE, MIN_SIDE, MAX_STEPS, MAX_PROMPT = 1536, 256, 60, 2000
MAX_QUEUE = 10
DEFAULT_TEMPLATE = ["-m", "{model}", "-p", "{prompt}", "-o", "{out}", "-W", "{w}", "-H", "{h}", "--seed", "{seed}", "--steps", "{steps}"]
TERMINAL = ("done", "failed", "cancelled")


class ImageError(Exception):
    pass


@dataclass
class ImageConfig:
    binary: str = ""
    model: str = ""
    args_template: list = field(default_factory=lambda: list(DEFAULT_TEMPLATE))
    timeout_s: int = 1800
    model_license: str = ""                # lo que el usuario anotó al poner el modelo: se muestra, no se interpreta

    @classmethod
    def load(cls, path: Path) -> "ImageConfig":
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(d, dict):
            return cls()
        t = d.get("args_template")
        ok_t = isinstance(t, list) and all(isinstance(x, str) for x in t) and "{prompt}" in t and "{out}" in t
        return cls(str(d.get("binary") or ""), str(d.get("model") or ""), t if ok_t else list(DEFAULT_TEMPLATE),
                   int(d.get("timeout_s") or 1800), str(d.get("model_license") or ""))

    def problems(self) -> list[str]:
        out = []
        if not self.binary or not os.path.isfile(self.binary) or not os.access(self.binary, os.X_OK):
            out.append("no hay un ejecutable de generación de imágenes configurado (p. ej. stable-diffusion.cpp). "
                       "Pon su ruta en `image_gen.json` del directorio de datos.")
        if not self.model or not os.path.isfile(self.model):
            out.append("no hay un modelo de imagen instalado: descarga uno con licencia que te sirva (p. ej. Z-Image-Turbo o FLUX.2 klein 4B) "
                       "y pon su ruta en `image_gen.json`. Andromeda no incluye ni descarga modelos por su cuenta.")
        return out


@dataclass
class ImageJob:
    id: str
    prompt: str
    w: int
    h: int
    seed: int
    steps: int
    status: str = "queued"                # queued | running | done | failed | cancelled
    out: str = ""                         # ruta relativa al proyecto
    error: str = ""
    created: float = field(default_factory=time.time)
    started: float = 0.0
    finished: float = 0.0
    log_tail: str = ""
    root: str = ""                          # carpeta del proyecto donde se guarda (cada petición puede traer la suya)

    def public(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "root"}
        return d


def validate(prompt: str, size: str | tuple | None, seed, steps) -> tuple[str, int, int, int, int]:
    p = (prompt or "").strip()
    if not p:
        raise ImageError("falta el prompt")
    if len(p) > MAX_PROMPT:
        raise ImageError(f"el prompt es demasiado largo ({len(p)} > {MAX_PROMPT})")
    if "\x00" in p:
        raise ImageError("el prompt contiene caracteres no válidos")
    w = h = 512
    if size:
        m = re.fullmatch(r"\s*(\d{3,4})\s*[x×]\s*(\d{3,4})\s*", size) if isinstance(size, str) else None
        if m:
            w, h = int(m.group(1)), int(m.group(2))
        elif isinstance(size, (tuple, list)) and len(size) == 2:
            w, h = int(size[0]), int(size[1])
        else:
            raise ImageError("tamaño no válido: usa «512x512»")
    if not (MIN_SIDE <= w <= MAX_SIDE and MIN_SIDE <= h <= MAX_SIDE) or w % 8 or h % 8:
        raise ImageError(f"el tamaño debe estar entre {MIN_SIDE} y {MAX_SIDE} px por lado y ser múltiplo de 8")
    if seed in (None, "", -1):
        seed = secrets.randbelow(2**31)
    try:
        seed = int(seed)
        steps = 8 if steps in (None, "") else int(steps)
    except (TypeError, ValueError) as exc:
        raise ImageError("semilla o pasos no válidos") from exc
    if not (0 <= seed < 2**32) or not (1 <= steps <= MAX_STEPS):
        raise ImageError(f"semilla fuera de rango o pasos fuera de 1–{MAX_STEPS}")
    return p, w, h, seed, steps


def mark_ai_png(data: bytes, prompt: str, seed: int) -> bytes:
    """Inserta un fragmento tEXt «generado por IA» antes de IEND. Si no es un PNG válido, lo devuelve intacto."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data
    i = data.rfind(b"IEND")
    if i < 8:
        return data
    end = i - 4                                           # empieza la longitud del fragmento IEND
    txt = [("Software", "Andromeda Lite"), ("Source", "AI-generated image"), ("Seed", str(seed)), ("Prompt", prompt[:500])]
    chunks = b""
    for k, v in txt:
        body = k.encode("latin-1") + b"\x00" + v.encode("latin-1", "replace")
        chunks += struct.pack(">I", len(body)) + b"tEXt" + body + struct.pack(">I", zlib.crc32(b"tEXt" + body) & 0xFFFFFFFF)
    return data[:end] + chunks + data[end:]


class ImageBackend:
    def __init__(self, cfg: ImageConfig, workspace_root: Path, *, out_dir: str = "outputs") -> None:
        self.cfg, self.root, self.out_dir = cfg, Path(workspace_root), out_dir
        self._jobs: dict[str, ImageJob] = {}
        self._order: list[str] = []
        self._procs: dict[str, subprocess.Popen] = {}
        self._cond = threading.Condition()
        self._stop = False
        self._worker: threading.Thread | None = None

    # ── API ─────────────────────────────────────────────────────────────────────────────────────
    def status(self) -> dict:
        pr = self.cfg.problems()
        return {"ready": not pr, "problems": pr, "model_license": self.cfg.model_license,
                "queued": sum(1 for j in self._jobs.values() if j.status == "queued"),
                "running": sum(1 for j in self._jobs.values() if j.status == "running")}

    def submit(self, prompt: str, size=None, seed=None, steps=None, root: Path | str | None = None) -> ImageJob:
        pr = self.cfg.problems()
        if pr:
            raise ImageError(pr[0] if len(pr) == 1 else " ".join(pr))
        p, w, h, s, st = validate(prompt, size, seed, steps)
        with self._cond:
            if sum(1 for j in self._jobs.values() if j.status in ("queued", "running")) >= MAX_QUEUE:
                raise ImageError(f"la cola está llena ({MAX_QUEUE} trabajos): cancela alguno o espera")
            job = ImageJob(secrets.token_hex(4), p, w, h, s, st, root=str(root or self.root))
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._ensure_worker()
            self._cond.notify_all()
        return job

    def get(self, job_id: str) -> ImageJob | None:
        return self._jobs.get(job_id)

    def list(self) -> list[dict]:
        return [self._jobs[i].public() for i in self._order[-50:]]

    def cancel(self, job_id: str) -> bool:
        with self._cond:
            j = self._jobs.get(job_id)
            if not j or j.status in TERMINAL:
                return False
            was_running = j.status == "running"
            j.status, j.finished = "cancelled", time.time()
            proc = self._procs.get(job_id)
            self._cond.notify_all()
        if was_running and proc is not None:
            _kill(proc)
        return True

    def wait(self, job_id: str, timeout: float | None = None) -> ImageJob:
        end = None if timeout is None else time.time() + timeout
        with self._cond:
            while True:
                j = self._jobs.get(job_id)
                if j is None:
                    raise ImageError("trabajo desconocido")
                if j.status in TERMINAL:
                    return j
                left = None if end is None else end - time.time()
                if left is not None and left <= 0:
                    return j
                self._cond.wait(0.25 if left is None else min(0.25, left))

    def close(self) -> None:
        with self._cond:
            self._stop = True
            for j in self._jobs.values():
                if j.status in ("queued", "running"):
                    j.status, j.finished = "cancelled", time.time()
            procs = list(self._procs.values())
            self._cond.notify_all()
        for p in procs:
            _kill(p)

    # ── trabajador ──────────────────────────────────────────────────────────────────────────────
    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="image-gen", daemon=True)
            self._worker.start()

    def _next(self) -> ImageJob | None:
        with self._cond:
            while not self._stop:
                for i in self._order:
                    j = self._jobs[i]
                    if j.status == "queued":
                        j.status, j.started = "running", time.time()
                        return j
                self._cond.wait(0.5)
        return None

    def _loop(self) -> None:
        while True:
            j = self._next()
            if j is None:
                return
            try:
                self._run(j)
            except Exception as exc:                                              # noqa: BLE001
                with self._cond:
                    if j.status == "running":
                        j.status, j.error = "failed", f"error inesperado: {type(exc).__name__}"
            finally:
                with self._cond:
                    j.finished = j.finished or time.time()
                    self._procs.pop(j.id, None)
                    self._cond.notify_all()

    def _run(self, j: ImageJob) -> None:
        rel = f"{self.out_dir}/imagen-{j.id}.png"
        base = Path(j.root or self.root)
        out = base / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        subs = {"model": self.cfg.model, "prompt": j.prompt, "out": str(out), "w": str(j.w), "h": str(j.h),
                "seed": str(j.seed), "steps": str(j.steps)}
        argv = [self.cfg.binary] + [_fill(a, subs) for a in self.cfg.args_template]
        from app.platform_support.env import build_child_env
        env = build_child_env("image_gen", allow=("LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"))
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                    cwd=str(base), **_popen_kw())
        except OSError as exc:
            with self._cond:
                j.status, j.error = "failed", f"no se pudo lanzar el generador: {exc.strerror or type(exc).__name__}"
            return
        with self._cond:
            if j.status == "cancelled":                                # canceló justo al arrancar
                _kill(proc)
                return
            self._procs[j.id] = proc
        tail = _drain(proc, self.cfg.timeout_s)
        with self._cond:
            j.log_tail = tail[-600:]
            if j.status == "cancelled":
                _unlink(out)
                return
            if tail == "\0timeout":
                j.status, j.error, j.log_tail = "failed", f"superó el tiempo máximo ({self.cfg.timeout_s} s)", ""
                _unlink(out)
                return
        if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            with self._cond:
                if j.status != "cancelled":
                    j.status, j.error = "failed", f"el generador terminó con código {proc.returncode} y sin imagen"
            _unlink(out)
            return
        try:
            out.write_bytes(mark_ai_png(out.read_bytes(), j.prompt, j.seed))
            (out.with_suffix(".json")).write_text(json.dumps(
                {"prompt": j.prompt, "seed": j.seed, "width": j.w, "height": j.h, "steps": j.steps, "model": Path(self.cfg.model).name,
                 "model_license": self.cfg.model_license, "generated_by_ai": True, "created": time.time()}, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            with self._cond:
                j.status, j.error = "failed", f"no se pudo guardar el resultado: {exc.strerror}"
            return
        with self._cond:
            if j.status == "running":
                j.status, j.out = "done", rel


def _fill(a: str, subs: dict) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: subs.get(m.group(1), m.group(0)), a)


def _popen_kw() -> dict:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name != "nt":
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        pass


def _unlink(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


def _drain(proc: subprocess.Popen, timeout_s: int) -> str:
    buf: list[bytes] = []

    def rd():
        for line in iter(proc.stdout.readline, b""):
            buf.append(line)
            if len(buf) > 200:
                del buf[:100]
    t = threading.Thread(target=rd, daemon=True)
    t.start()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill(proc)
        proc.wait()
        return "\0timeout"
    t.join(2)
    return b"".join(buf).decode("utf-8", "replace")
