"""
tts_neural.py — Voz neuronal LOCAL para leer las respuestas en voz alta (1.4), con Piper.

Por qué Piper como programa aparte y no como paquete Python: el motor (MIT) lleva dentro espeak-ng (GPL). Andromeda se distribuye
bajo MIT, así que NO lo mete en el instalable: el usuario lo descarga a petición (con consentimiento, como el modelo de dictado) y
se ejecuta como proceso independiente. Las voces son modelos ONNX de rhasspy/piper-voices (cada una con su licencia; ver CATALOG).

  · Motor: binario oficial `rhasspy/piper` 2023.11.14-2 desde GitHub, con SHA-256 fijado por plataforma → <datos>/tts/piper/
  · Voces: `<datos>/tts/voices/<id>.onnx` + `.onnx.json`, bajadas de Hugging Face (tamaño y SHA-256 LFS del servidor)
  · Síntesis: `piper --model … --output_raw` (texto por stdin, PCM 16 bit mono por stdout) → se empaqueta como WAV
Todo pasa por netpolicy (modo «Sin red»), va a un directorio temporal y solo se coloca si tamaño y SHA-256 coinciden.
Verificado aquí: la descarga del motor real de GitHub y que arranca. NO verificado: voces reales (Hugging Face no es accesible desde este
entorno) ni la calidad de la voz; los tests usan un servidor falso y un «piper» de pega.
"""
from __future__ import annotations

import asyncio
import threading
import hashlib
import io
import logging
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import wave
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.security.netpolicy import guarded_client

logger = logging.getLogger("andromeda.tts")

ENGINE_VERSION = "2023.11.14-2"
# (sistema-arquitectura) → (archivo, SHA-256, MB aprox.)
ENGINE = {
    "linux-x86_64":  ("piper_linux_x86_64.tar.gz",  "a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992", 26),
    "linux-aarch64": ("piper_linux_aarch64.tar.gz", "fea0fd2d87c54dbc7078d0f878289f404bd4d6eea6e7444a77835d1537ab88eb", 26),
    "macos-x86_64":  ("piper_macos_x64.tar.gz",     "ced85c0a3df13945b1e623b878a48fdc2854d5c485b4b67f62857cf551deaf8b", 19),
    "macos-aarch64": ("piper_macos_aarch64.tar.gz", "6b1eb03b3735946cb35216e063e7eebcc33a6bbf5dd96ec0217959bf1cdcb0cc", 19),
    "windows-amd64": ("piper_windows_amd64.zip",    "f3c58906402b24f3a96d92145f58acba6d86c9b5db896d207f78dc80811efcea", 22),
}
# id → idioma de la interfaz, ruta en el repositorio, MB aprox., licencia del conjunto de datos (a confirmar en la ficha del modelo)
CATALOG = {
    "es_ES-davefx-medium":  {"lang": "es", "path": "es/es_ES/davefx/medium",  "approx_mb": 63, "name": "Español (España) · davefx", "license": "CC0"},
    "ca_ES-upc_ona-medium": {"lang": "ca", "path": "ca/ca_ES/upc_ona/medium", "approx_mb": 63, "name": "Català · Ona",             "license": "CC-BY-4.0"},
    "en_US-lessac-medium":  {"lang": "en", "path": "en/en_US/lessac/medium",  "approx_mb": 63, "name": "English (US) · Lessac",   "license": "Blizzard 2013 (uso no comercial según ficha)"},
    "de_DE-thorsten-medium": {"lang": "de", "path": "de/de_DE/thorsten/medium", "approx_mb": 63, "name": "Deutsch · Thorsten",     "license": "CC0"},
    "fr_FR-siwis-medium":   {"lang": "fr", "path": "fr/fr_FR/siwis/medium",   "approx_mb": 63, "name": "Français · Siwis",        "license": "CC-BY-4.0"},
    "zh_CN-huayan-medium":  {"lang": "zh", "path": "zh/zh_CN/huayan/medium",  "approx_mb": 63, "name": "中文 · Huayan",           "license": "ver ficha"},
}
HF_REPO = "rhasspy/piper-voices"
MAX_TEXT = 1500
SYNTH_TIMEOUT_S = 60
_IDLE = {"status": "idle", "item": None, "progress": 0, "done_bytes": 0, "total_bytes": 0, "error": ""}
STATE: dict = dict(_IDLE)
_task: asyncio.Task | None = None
_synthesis_lock = threading.Lock()  # limita síntesis reales incluso cuando el cliente cancela


class TtsError(Exception):
    """Error mostrable al usuario."""


# ── rutas y estado ──────────────────────────────────────────────────────────────────────────────
def hf_base() -> str:
    return (os.environ.get("ANDROMEDA_HF_BASE") or "https://huggingface.co").rstrip("/")


def gh_base() -> str:
    return (os.environ.get("ANDROMEDA_PIPER_BASE") or "https://github.com/rhasspy/piper/releases/download").rstrip("/")


def platform_key() -> str:
    sysname = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)
    m = platform.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "amd64" if sysname == "windows" else "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(m, m)
    if sysname == "windows":
        arch = "amd64"
    return f"{sysname}-{arch}"


def root(data_dir: Path) -> Path:
    return Path(os.environ.get("ANDROMEDA_TTS_DIR") or (data_dir / "tts"))


def engine_dir(data_dir: Path) -> Path:
    return root(data_dir) / "piper"


def engine_bin(data_dir: Path) -> Path | None:
    exe = engine_dir(data_dir) / ("piper.exe" if sys.platform == "win32" else "piper")
    return exe if exe.is_file() else None


def voice_files(data_dir: Path, vid: str) -> tuple[Path, Path]:
    d = root(data_dir) / "voices"
    return d / f"{vid}.onnx", d / f"{vid}.onnx.json"


def voice_installed(data_dir: Path, vid: str) -> bool:
    a, b = voice_files(data_dir, vid)
    return a.is_file() and b.is_file()


def installed_voices(data_dir: Path) -> list[str]:
    return [v for v in CATALOG if voice_installed(data_dir, v)]


def voice_for(data_dir: Path, lang: str, wanted: str = "") -> str | None:
    """Voz instalada para `lang` (o la pedida si está instalada)."""
    if wanted and wanted in CATALOG and voice_installed(data_dir, wanted):
        return wanted
    base = (lang or "").split("-")[0].lower()
    for vid, spec in CATALOG.items():
        if spec["lang"] == base and voice_installed(data_dir, vid):
            return vid
    return None


def info(data_dir: Path) -> dict:
    key = platform_key()
    eng = ENGINE.get(key)
    return {
        "engine": {"installed": engine_bin(data_dir) is not None, "supported": eng is not None, "platform": key, "version": ENGINE_VERSION,
                   "approx_mb": eng[2] if eng else 0, "host": urlparse(gh_base()).hostname or "", "license": "MIT (programa independiente; incluye espeak-ng GPL)"},
        "voices": [{"id": v, **{k: s[k] for k in ("lang", "name", "approx_mb", "license")}, "installed": voice_installed(data_dir, v)} for v, s in CATALOG.items()],
        "hf_host": urlparse(hf_base()).hostname or "", "path": str(root(data_dir)), "job": dict(STATE),
    }


def _reset(**kw) -> None:
    STATE.clear(); STATE.update(_IDLE); STATE.update(kw)


# ── instalación ─────────────────────────────────────────────────────────────────────────────────
async def _download(client: httpx.AsyncClient, url: str, dest: Path, expect_size: int | None, expect_sha: str | None) -> None:
    h = hashlib.sha256()
    size = 0
    async with client.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60, connect=15)) as r:
        r.raise_for_status()
        if not STATE["total_bytes"] and r.headers.get("content-length", "").isdigit():
            STATE["total_bytes"] = int(r.headers["content-length"])
        with open(dest, "wb") as f:
            async for chunk in r.aiter_bytes(1 << 20):
                f.write(chunk); h.update(chunk); size += len(chunk)
                STATE["done_bytes"] += len(chunk)
                STATE["progress"] = min(99, int(STATE["done_bytes"] * 100 / (STATE["total_bytes"] or STATE["done_bytes"] or 1)))
    if expect_size is not None and size != expect_size:
        raise RuntimeError(f"tamaño incorrecto en {dest.name}: {size} ≠ {expect_size}")
    if expect_sha and h.hexdigest() != expect_sha:
        raise RuntimeError(f"la suma SHA-256 de {dest.name} no coincide")


def _safe_extract(archive: Path, dest: Path) -> None:
    """Descomprime sin permitir rutas que salgan de `dest` ni enlaces fuera de él."""
    dest.mkdir(parents=True, exist_ok=True)
    base = dest.resolve()
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if not (base / n).resolve().is_relative_to(base):
                    raise RuntimeError("el archivo del motor contiene una ruta no permitida")
            z.extractall(dest)  # nosec B202 — rutas validadas contra dest antes de extraer
        return
    with tarfile.open(archive) as t:
        for m in t.getmembers():
            if not (base / m.name).resolve().is_relative_to(base) or m.isdev():
                raise RuntimeError("el archivo del motor contiene una entrada no permitida")
            if m.issym() or m.islnk():
                if os.path.isabs(m.linkname) or m.linkname.startswith(("/", "\\")):
                    raise RuntimeError("el archivo del motor contiene un enlace fuera de su carpeta")
                # Enlace simbólico: relativo a la carpeta de la entrada. Enlace DURO: relativo a la RAÍZ del archivo (así lo extrae tarfile).
                tgt = (base / m.linkname) if m.islnk() else ((base / m.name).parent / m.linkname)
                if not tgt.resolve().is_relative_to(base):
                    raise RuntimeError("el archivo del motor contiene un enlace fuera de su carpeta")
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest, filter="data")     # defensa en profundidad (Python con filtros de extracción)
        else:
            t.extractall(dest)            # noqa: S202 — entradas validadas arriba  # nosec B202 — entradas validadas antes de extraer


async def _install_engine(client: httpx.AsyncClient, data_dir: Path, tmp: Path) -> None:
    key = platform_key()
    if key not in ENGINE:
        raise RuntimeError(f"no hay motor de voz neuronal para esta plataforma ({key})")
    asset, sha, mb = ENGINE[key]
    STATE.update(item="engine", total_bytes=mb * 1_000_000, done_bytes=0)
    arc = tmp / asset
    await _download(client, f"{gh_base()}/{ENGINE_VERSION}/{asset}", arc, None, os.environ.get("ANDROMEDA_PIPER_SHA256") or sha)
    stage = tmp / "engine"
    _safe_extract(arc, stage)
    inner = stage / "piper"
    if not inner.is_dir():
        raise RuntimeError("el archivo del motor no contiene la carpeta «piper»")
    final = engine_dir(data_dir)
    shutil.rmtree(final, ignore_errors=True)
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(inner), str(final))
    exe = engine_bin(data_dir)
    if exe is None:
        raise RuntimeError("el motor descargado no incluye el ejecutable")
    if sys.platform != "win32":
        exe.chmod(0o755)


async def _install_voice(client: httpx.AsyncClient, data_dir: Path, vid: str, tmp: Path) -> None:
    spec = CATALOG[vid]
    STATE.update(item=vid, done_bytes=0, total_bytes=0, progress=0)
    base = hf_base()
    r = await client.get(f"{base}/api/models/{HF_REPO}/tree/main/{spec['path']}", timeout=20)
    r.raise_for_status()
    want = {f"{vid}.onnx", f"{vid}.onnx.json"}
    files = {Path(e["path"]).name: e for e in r.json() if e.get("type") == "file" and Path(e["path"]).name in want}
    if want - set(files):
        raise RuntimeError("el repositorio no contiene los ficheros de la voz")
    STATE["total_bytes"] = sum(int(e.get("size") or 0) for e in files.values())
    for name, e in files.items():
        await _download(client, f"{base}/{HF_REPO}/resolve/main/{spec['path']}/{name}", tmp / name,
                        int(e["size"]) if e.get("size") is not None else None, (e.get("lfs") or {}).get("oid"))
    dst = root(data_dir) / "voices"
    dst.mkdir(parents=True, exist_ok=True)
    for name in want:
        (tmp / name).replace(dst / name)


async def run(data_dir: Path, vid: str, guard=None) -> None:
    """Instala el motor (si falta) y la voz `vid`. Actualiza STATE; nunca lanza."""
    tmp = root(data_dir) / ".partial"
    _reset(status="downloading", item=vid)
    try:
        if guard:
            guard("tts-engine", gh_base(), "motor de voz neuronal")
            guard("tts-voice", hf_base(), f"voz {vid}")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        async with guarded_client("tts_download", trust_env=True) as client:
            if engine_bin(data_dir) is None:
                await _install_engine(client, data_dir, tmp)
            await _install_voice(client, data_dir, vid, tmp)
        STATE.update(status="ready", progress=100, error="")
    except asyncio.CancelledError:
        STATE.update(status="cancelled", error="")
        raise
    except Exception as exc:                                     # noqa: BLE001
        logger.warning(f"Instalación de la voz neuronal falló: {exc}")
        STATE.update(status="error", error=str(exc)[:200])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start(data_dir: Path, vid: str, guard=None) -> bool:
    global _task
    if _task and not _task.done():
        return False
    from app.core.background import spawn
    _task = spawn(run(data_dir, vid, guard), name="tts-install")
    return True


def cancel() -> bool:
    if _task and not _task.done():
        _task.cancel()
        return True
    return False


def remove_voice(data_dir: Path, vid: str) -> bool:
    gone = False
    for f in voice_files(data_dir, vid):
        if f.exists():
            f.unlink(); gone = True
    return gone


def remove_all(data_dir: Path) -> bool:
    r = root(data_dir)
    if r.exists():
        shutil.rmtree(r)
        _reset()
        return True
    return False


# ── síntesis ────────────────────────────────────────────────────────────────────────────────────
def _sample_rate(cfg: Path) -> int:
    import json
    try:
        return int(json.loads(cfg.read_text(encoding="utf-8"))["audio"]["sample_rate"])
    except Exception:                                            # noqa: BLE001
        return 22050


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def synthesize(data_dir: Path, vid: str, text: str, rate: float = 1.0) -> bytes:
    """Texto → WAV (bloqueante: llamar en un hilo). Lanza TtsError con un mensaje claro."""
    exe = engine_bin(data_dir)
    if exe is None:
        raise TtsError("El motor de voz neuronal no está instalado.")
    if vid not in CATALOG or not voice_installed(data_dir, vid):
        raise TtsError("Esa voz no está instalada.")
    text = (text or "").strip()
    if not text:
        raise TtsError("No hay texto que leer.")
    if len(text) > MAX_TEXT:
        raise TtsError(f"El texto es demasiado largo (máximo {MAX_TEXT} caracteres por petición).")
    onnx, cfg = voice_files(data_dir, vid)
    scale = round(1.0 / min(2.0, max(0.5, float(rate or 1.0))), 3)
    from app.platform_support.env import build_child_env
    env = build_child_env("tts", extra={"LD_LIBRARY_PATH": str(exe.parent), "DYLD_LIBRARY_PATH": str(exe.parent)})
    try:
        with _synthesis_lock:
            p = subprocess.run([str(exe), "--model", str(onnx), "--config", str(cfg), "--output_raw", "--length_scale", str(scale)],
                               input=(text + "\n").encode("utf-8"), capture_output=True, timeout=SYNTH_TIMEOUT_S, cwd=str(exe.parent), env=env, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TtsError("La síntesis tardó demasiado.") from exc
    except OSError as exc:
        raise TtsError(f"No se pudo ejecutar el motor de voz: {exc}") from exc
    if p.returncode != 0 or not p.stdout:
        raise TtsError("El motor de voz falló: " + (p.stderr.decode("utf-8", "replace").strip().splitlines() or ["sin detalle"])[-1][:160])
    return pcm_to_wav(p.stdout, _sample_rate(cfg))
