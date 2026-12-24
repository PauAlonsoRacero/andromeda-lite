"""
voice.py — Dictado local (STT) para el chat por voz (1.3).

Sin nube: el audio se procesa en la máquina y se borra al terminar.
Motores (en este orden; el primero disponible):
  1. faster-whisper (paquete opcional `pip install faster-whisper`, licencia MIT) con un modelo YA
     descargado en `<datos>/models/whisper` o en ANDROMEDA_WHISPER_MODEL. Nunca descarga solo:
     bajar un modelo es una decisión del usuario (Ajustes → Voz → Instalar modelo, ver voice_install.py).
  2. whisper.cpp (`whisper-cli` en el PATH o ANDROMEDA_WHISPER_BIN) con un modelo .bin en
     ANDROMEDA_WHISPER_MODEL; necesita ffmpeg para convertir el audio del navegador.
NO verificado con audio real ni modelos reales en este entorno (solo con un motor falso).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

MAX_BYTES = 25 * 1024 * 1024
LANGS = {"es", "en", "ca", "de", "fr", "zh", "auto"}


class VoiceError(Exception):
    """Error mostrable al usuario."""


class Transcriber(Protocol):
    name: str

    def available(self) -> tuple[bool, str]: ...
    def transcribe(self, path: Path, language: str | None) -> str: ...


def _model_dir(data_dir: Path) -> Path:
    return Path(os.environ.get("ANDROMEDA_WHISPER_MODEL") or (data_dir / "models" / "whisper"))


class FasterWhisper:
    name = "faster-whisper"

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self._model = None

    def available(self) -> tuple[bool, str]:
        from app.media.voice_install import package_available
        if not package_available():                 # R1: sin importar el paquete (y PyAV) solo para comprobar
            return False, "falta el paquete faster-whisper"
        d = _model_dir(self.data_dir)
        if not (d / "model.bin").is_file():
            return False, f"falta el modelo en {d}"
        return True, ""

    def transcribe(self, path: Path, language: str | None) -> str:
        from faster_whisper import WhisperModel
        if self._model is None:
            self._model = WhisperModel(str(_model_dir(self.data_dir)), local_files_only=True)
        lang = None if language in (None, "", "auto") else language
        segs, _info = self._model.transcribe(str(path), language=lang, vad_filter=True)
        return " ".join(s.text.strip() for s in segs).strip()


class WhisperCpp:
    name = "whisper.cpp"

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir

    def _bin(self) -> str | None:
        return os.environ.get("ANDROMEDA_WHISPER_BIN") or shutil.which("whisper-cli")

    def available(self) -> tuple[bool, str]:
        if not self._bin():
            return False, "falta whisper-cli"
        m = _model_dir(self.data_dir)
        if not m.is_file():
            return False, f"falta el modelo (.bin) en {m}"
        if not shutil.which("ffmpeg"):
            return False, "falta ffmpeg para convertir el audio"
        return True, ""

    def transcribe(self, path: Path, language: str | None) -> str:
        wav = path.with_suffix(".wav")
        try:
            from app.platform_support.env import build_child_env
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-ar", "16000", "-ac", "1", str(wav)],
                           check=True, timeout=120, capture_output=True, env=build_child_env("ffmpeg"))
            args = [self._bin(), "-m", str(_model_dir(self.data_dir)), "-f", str(wav), "-nt", "-np"]
            if language and language != "auto":
                args += ["-l", language]
            out = subprocess.run(args, check=True, timeout=300, capture_output=True, text=True, env=build_child_env("whisper"))
            return out.stdout.strip()
        except (subprocess.SubprocessError, OSError) as exc:
            raise VoiceError("No se pudo transcribir el audio con whisper.cpp.") from exc
        finally:
            wav.unlink(missing_ok=True)


def pick(data_dir: Path, engines: list | None = None):
    """Primer motor disponible y, si no hay, la lista de motivos."""
    reasons = []
    for e in engines or [FasterWhisper(data_dir), WhisperCpp(data_dir)]:
        ok, why = e.available()
        if ok:
            return e, []
        reasons.append(f"{e.name}: {why}")
    return None, reasons


def transcribe_bytes(engine, data: bytes, language: str | None, tmp_dir: Path, suffix: str = ".webm") -> str:
    """Escribe el audio en un temporal, transcribe y lo borra SIEMPRE."""
    if not data:
        raise VoiceError("No llegó audio.")
    if len(data) > MAX_BYTES:
        raise VoiceError("El audio es demasiado largo.")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=suffix, dir=tmp_dir)
    p = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return engine.transcribe(p, language)
    finally:
        p.unlink(missing_ok=True)
