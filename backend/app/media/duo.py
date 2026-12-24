"""duo.py — dos voces locales para un resumen hablado: las de Piper instaladas o las que ya trae el sistema. Nada sale de la máquina.

macOS: `say`. Windows: System.Speech con PowerShell. Linux: `espeak-ng` si está. Con una sola voz para el idioma, la segunda persona es la misma con
otro tono. El texto y los nombres viajan en archivos o en variables propias, nunca dentro de una orden."""
from __future__ import annotations

import array
import io
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.media import tts_neural as piper
from app.platform_support.env import build_child_env

TIMEOUT_S = 90
GAP_S = 0.28
RATE = 22050
SHIFT = 0.88                                               # la misma voz, algo más grave
# Voces de broma de macOS y las antiguas, que suenan a robot.
_NOVELTY = {"albert", "bad news", "bahh", "bells", "boing", "bubbles", "cellos", "deranged", "good news", "hysterical", "jester", "organ", "pipe organ", "superstar", "trinoids", "whisper", "wobble", "zarvox",
            "fred", "junior", "kathy", "ralph", "princess", "eddy", "flo", "grandma", "grandpa", "reed", "rocko", "sandy", "shelley"}


class DuoError(ValueError):
    pass


@dataclass(frozen=True)
class Voice:
    engine: str                                           # piper | say | sapi | espeak
    id: str
    pitch: float = 1.0


def _run(cmd: list[str], *, extra: dict | None = None, allow: tuple = ()) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT_S, env=build_child_env("tts", allow=allow, extra=extra), check=False)
    except subprocess.TimeoutExpired as exc:
        raise DuoError("la voz del sistema tardó demasiado") from exc
    except OSError as exc:
        raise DuoError(f"no se pudo usar la voz del sistema: {exc}") from exc
    if p.returncode != 0:
        raise DuoError("la voz del sistema falló: " + (p.stderr.decode("utf-8", "replace").strip().splitlines() or ["sin detalle"])[-1][:160])
    return p.stdout.decode("utf-8", "replace")


def parse_say(listing: str, lang: str) -> list[str]:
    """Voces de `say -v ?` para un idioma: primero las mejoradas y del país de siempre; fuera las de broma."""
    casa = {"es": "es_ES", "en": "en_US", "ca": "ca_ES", "de": "de_DE", "fr": "fr_FR", "zh": "zh_CN"}.get(lang, "")
    out = []
    for linea in listing.splitlines():
        m = re.match(r"^(.+?)\s{1,}([a-z]{2,3}[_-][A-Za-z0-9]+)\s+#", linea)
        if not m or m.group(2)[:2] != lang:
            continue
        nombre = m.group(1).strip()
        if re.sub(r"\s*\(.*\)$", "", nombre).lower() in _NOVELTY:
            continue
        mejor = 0 if re.search(r"premium", nombre, re.I) else 1 if re.search(r"enhanced|mejorada|millorada|erweitert|améliorée", nombre, re.I) else 2
        out.append((mejor, m.group(2).replace("-", "_") != casa, len(out), nombre))
    # La misma persona en dos calidades no es otra voz.
    vistos: dict[str, str] = {}
    for *_, nombre in sorted(out):
        vistos.setdefault(re.sub(r"\s*\(.*\)$", "", nombre), nombre)
    return list(vistos.values())


_PS_LIST = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.GetInstalledVoices() | Where-Object {$_.Enabled} | ForEach-Object { $_.VoiceInfo.Culture.Name + '|' + $_.VoiceInfo.Name }"
_PS_SAY = ("Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SelectVoice($env:ANDROMEDA_DUO_VOICE); "
           "$s.SetOutputToWaveFile($env:ANDROMEDA_DUO_OUT); $s.Speak([IO.File]::ReadAllText($env:ANDROMEDA_DUO_IN,[Text.Encoding]::UTF8)); $s.Dispose()")


def _powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


def system_voices(lang: str) -> list[Voice]:
    try:
        if sys.platform == "darwin":
            return [Voice("say", n) for n in parse_say(_run(["/usr/bin/say", "-v", "?"]), lang)]
        if sys.platform == "win32":
            if not (ps := _powershell()):
                return []
            pares = [x.strip().split("|", 1) for x in _run([ps, "-NoProfile", "-NonInteractive", "-Command", _PS_LIST]).splitlines() if "|" in x]
            return [Voice("sapi", n) for c, n in pares if c.lower().startswith(lang)]
        exe = shutil.which("espeak-ng")
        cod = {"zh": "cmn"}.get(lang, lang)
        return [Voice("espeak", f"{cod}+f3"), Voice("espeak", f"{cod}+m3")] if exe and any(re.match(rf"\s*\d+\s+{cod}(?:-|\s)", x) for x in _run([exe, f"--voices={cod}"]).splitlines()) else []
    except DuoError:
        return []


def pair(data_dir: Path, lang: str) -> tuple[Voice, Voice] | None:
    """Las dos voces, o None si esta máquina no tiene ninguna para ese idioma."""
    vs: list[Voice] = []
    if piper.engine_bin(data_dir) and (v := piper.voice_for(data_dir, lang)):
        vs.append(Voice("piper", v))
    vs += system_voices(lang)
    if not vs:
        return None
    return (vs[0], vs[1]) if len(vs) > 1 else (vs[0], Voice(vs[0].engine, vs[0].id, SHIFT))


def _pieces(text: str, n: int) -> list[str]:
    out = [""]
    for p in re.split(r"(?<=[.!?;:,。！？])\s*", text):
        if len(out[-1]) + len(p) + 1 > n and out[-1]:
            out.append("")
        out[-1] = f"{out[-1]} {p}".strip()
    return [x[:n] for x in out if x]


def speak(data_dir: Path, v: Voice, text: str) -> bytes:
    """Texto → WAV mono de 16 bits. Bloqueante."""
    text = " ".join(text.split())
    if not text:
        raise DuoError("no hay texto que leer")
    if v.engine == "piper":
        try:
            return join([piper.synthesize(data_dir, v.id, t) for t in _pieces(text, piper.MAX_TEXT)], gap=0.05)[0]
        except piper.TtsError as exc:
            raise DuoError(str(exc)) from exc
    with tempfile.TemporaryDirectory(prefix="andromeda-voz-") as tmp:
        ent, sal = Path(tmp) / "t.txt", Path(tmp) / "t.wav"
        ent.write_text(text, encoding="utf-8")
        if v.engine == "say":
            _run(["/usr/bin/say", "-v", v.id, "-f", str(ent), "-o", str(sal), "--file-format=WAVE", f"--data-format=LEI16@{RATE}"])
        elif v.engine == "sapi":
            ps = _powershell()
            if not ps:
                raise DuoError("no hay voz del sistema")
            _run([ps, "-NoProfile", "-NonInteractive", "-Command", _PS_SAY], extra={"ANDROMEDA_DUO_VOICE": v.id, "ANDROMEDA_DUO_IN": str(ent), "ANDROMEDA_DUO_OUT": str(sal)})
        else:
            _run([shutil.which("espeak-ng") or "espeak-ng", "-v", v.id, "-s", "160", "-f", str(ent), "-w", str(sal)])
        try:
            return sal.read_bytes()
        except OSError as exc:
            raise DuoError("la voz del sistema no ha dejado ningún audio") from exc


def _pcm(data: bytes, rate: int, pitch: float) -> array.array:
    """Muestras mono a `rate`. `pitch` cambia el tono (y un poco el ritmo) leyendo más deprisa o más despacio."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            ch, ancho, r, crudo = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise DuoError("la voz ha devuelto un audio que no se puede leer") from exc
    if ancho != 2:
        raise DuoError("la voz ha devuelto un audio que no es de 16 bits")
    a = array.array("h", crudo[:len(crudo) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    a = a[::ch] if ch > 1 else a
    paso = r / rate * pitch
    if abs(paso - 1) < 1e-6 or len(a) < 2:
        return a
    n = int((len(a) - 1) / paso)
    return array.array("h", [int(a[j := int(i * paso)] + (a[j + 1] - a[j]) * (i * paso - j)) for i in range(n)])


def join(parts: list[bytes], *, pitches: list[float] | None = None, gap: float = GAP_S, rate: int = RATE) -> tuple[bytes, list[float]]:
    """Une los turnos con una pausa. → (WAV, segundo en que empieza cada uno)."""
    todo, inicios = array.array("h"), []
    for i, p in enumerate(parts):
        inicios.append(round(len(todo) / rate, 2))
        todo.extend(_pcm(p, rate, (pitches or [1.0] * len(parts))[i]))
        todo.extend(array.array("h", bytes(2 * int(rate * gap))))
    if sys.byteorder == "big":
        todo.byteswap()
    return piper.pcm_to_wav(todo.tobytes(), rate), inicios


def voices_for(data_dir: Path, lang: str) -> tuple[Callable[[str, str], bytes], str] | None:
    """(quién, texto) → WAV con el tono ya puesto, y el nombre del motor. None sin voces."""
    par = pair(data_dir, lang)
    if par is None:
        return None
    por = dict(zip("AB", par, strict=True))

    def di(quien: str, texto: str) -> bytes:
        v = por[quien]
        w = speak(data_dir, v, texto)
        return w if v.pitch == 1.0 else join([w], pitches=[v.pitch], gap=0)[0]
    return di, par[0].engine
