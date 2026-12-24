"""tts_engine.py — interfaz `TTSEngine` (8.4): Piper hoy; Kokoro u otros mañana, sin tocar las rutas. Sin dependencias nuevas.

Todo motor se ejecuta como PROCESO EXTERNO descargado por el usuario (no enlazado en el paquete) y declara su licencia para mostrarla en la interfaz.
"""
from __future__ import annotations

from pathlib import Path
from typing import Protocol


class TTSEngine(Protocol):
    id: str
    license: str
    external_process: bool

    def available(self, data_dir: Path) -> bool: ...
    def voices(self, data_dir: Path) -> list[str]: ...
    def synthesize(self, data_dir: Path, voice: str, text: str, rate: float = 1.0) -> bytes: ...


class PiperEngine:
    id = "piper"
    external_process = True
    license = "Motor: MIT (rhasspy/piper, archivado oct-2025); lleva espeak-ng (GPL) dentro, por eso va como proceso aparte. Cada voz tiene su licencia."

    def available(self, data_dir: Path) -> bool:
        from app.media import tts_neural as t
        return t.engine_bin(Path(data_dir)) is not None

    def voices(self, data_dir: Path) -> list[str]:
        from app.media import tts_neural as t
        return t.installed_voices(Path(data_dir))

    def synthesize(self, data_dir: Path, voice: str, text: str, rate: float = 1.0) -> bytes:
        from app.media import tts_neural as t
        return t.synthesize(Path(data_dir), voice, text, rate)


class NullEngine:
    """Sin voz neuronal: la interfaz cae a la del sistema (Web Speech)."""
    id = "system"
    external_process = False
    license = "Voz del sistema operativo (la pone el navegador/webview)"

    def available(self, data_dir: Path) -> bool:
        return False

    def voices(self, data_dir: Path) -> list[str]:
        return []

    def synthesize(self, data_dir: Path, voice: str, text: str, rate: float = 1.0) -> bytes:
        raise RuntimeError("el motor del sistema se usa en el navegador, no en el servidor")


ENGINES: dict[str, TTSEngine] = {"piper": PiperEngine(), "system": NullEngine()}


def pick(data_dir: Path, preferred: str = "piper") -> TTSEngine:
    e = ENGINES.get(preferred)
    if e is not None and e.available(Path(data_dir)):
        return e
    return ENGINES["system"]
