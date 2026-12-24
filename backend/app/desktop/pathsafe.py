"""pathsafe.py — PMN-022/023: validación de rutas para diálogos, «revelar» y drops. Lógica pura (sin tocar el SO salvo
`os.path.realpath`/`lstat` en `check_path`, que se pueden inyectar).

Rechaza: vacío, NUL/control, demasiado larga, `..`, UNC/dispositivo (`\\\\srv\\share`, `//srv/x`, `\\\\?\\`, `\\\\.\\`) salvo lista
explícita, nombres reservados de Windows, flujos alternos (`a.txt:s`), y cualquier ruta cuyo `realpath` (symlinks/junctions)
caiga fuera de las raíces concedidas. Compara en NFC y sin distinguir mayúsculas en macOS/Windows (el SO por defecto).
Las rutas las ELIGE el usuario (diálogo/drop) o salen de carpetas registradas; una ruta propuesta por el modelo nunca sustituye eso.
NO probado: junctions/OneDrive/iCloud reales, rutas largas de Windows (`\\\\?\\`), NFD de HFS+/APFS reales, `explorer /select,`/`open -R`.
"""
from __future__ import annotations

import os
import posixpath
import re
import unicodedata
from dataclasses import dataclass

MAX_LEN = {"win32": 32000, "darwin": 1024 * 4, "linux": 4096}
_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_CASE_INSENSITIVE = ("win32", "darwin")
# Rutas sensibles: un drop/diálogo hacia ellas exige selección explícita, nunca se adjuntan por arrastre.
_SENSITIVE_PARTS = (".ssh", ".aws", ".gnupg", ".kube", ".docker", "keychains", ".netrc", "credentials", "login data",
                    "cookies", "appdata/roaming/microsoft/credentials", "library/cookies", ".config/gcloud")
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""
    path: str = ""


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _fold(s: str, platform: str) -> str:
    s = nfc(s)
    return s.casefold() if platform in _CASE_INSENSITIVE else s


def is_unc_or_device(raw: str) -> bool:
    r = raw.replace("/", "\\")
    return r.startswith("\\\\")


def lexical_check(raw, platform: str) -> Verdict:
    if not isinstance(raw, str) or not raw.strip():
        return Verdict(False, "empty")
    if _CTRL.search(raw):
        return Verdict(False, "control-chars")
    if len(raw) > MAX_LEN.get(platform, 4096):
        return Verdict(False, "too-long")
    if is_unc_or_device(raw):
        return Verdict(False, "unc-or-device")
    parts = re.split(r"[\\/]" if platform == "win32" else r"/", raw)
    if ".." in parts:
        return Verdict(False, "dotdot")
    if platform == "win32":
        tail = raw[2:] if re.match(r"^[A-Za-z]:", raw) else raw
        if ":" in tail:
            return Verdict(False, "alternate-stream")
        for p in parts:
            stem = p.split(".")[0].strip().lower()
            if stem in _WIN_RESERVED:
                return Verdict(False, "reserved-name")
            if p and (p.endswith(" ") or p.endswith(".")) and p not in (".", ".."):
                return Verdict(False, "trailing-dot-space")
    return Verdict(True)


def is_within(path: str, root: str, platform: str) -> bool:
    p, r = _fold(path, platform), _fold(root, platform)
    sep = "\\" if platform == "win32" else "/"
    r = r.rstrip("\\/") or sep
    return p == r or p.startswith(r + sep) or (r == sep and p.startswith(sep))


def check_path(raw, *, platform: str, roots, realpath=os.path.realpath) -> Verdict:
    """Ruta absoluta confinada a `roots`. `realpath` resuelve symlinks/junctions: si escapa → `symlink-escape`."""
    v = lexical_check(raw, platform)
    if not v.ok:
        return v
    ap = raw if (os.path.isabs(raw) or (platform == "win32" and re.match(r"^[A-Za-z]:[\\/]", raw)) or raw.startswith("/")) else None
    if ap is None:
        return Verdict(False, "not-absolute")
    roots = [r for r in (roots or []) if isinstance(r, str) and r]
    if not roots:
        return Verdict(False, "no-roots")
    real = realpath(ap)
    if not any(is_within(ap, r, platform) or is_within(real, realpath(r), platform) for r in roots):
        return Verdict(False, "outside-roots")
    if not any(is_within(real, realpath(r), platform) for r in roots):
        return Verdict(False, "symlink-escape")
    return Verdict(True, "", real)


def is_sensitive(raw: str) -> bool:
    low = nfc(raw).replace("\\", "/").lower()
    return any(f"/{p}" in low or low.endswith(p) for p in _SENSITIVE_PARTS)


def classify_drop(raw, *, platform: str, roots=None, realpath=os.path.realpath) -> Verdict:
    """PMN-023: un drop con ruta completa. Sensible → `sensitive` (hay que elegirla con el diálogo, no arrastrarla);
    si hay `roots` además debe estar dentro."""
    v = lexical_check(raw, platform)
    if not v.ok:
        return v
    if is_sensitive(raw):
        return Verdict(False, "sensitive")
    return check_path(raw, platform=platform, roots=roots, realpath=realpath) if roots else Verdict(True, "", raw)


def cloud_placeholder(path: str, platform: str, win_attrs: int | None = None) -> bool:
    """¿Es un marcador de nube sin contenido local? (no descarga nada). macOS: `.nombre.icloud`; Windows: atributos de recall."""
    if platform == "darwin":
        base = posixpath.basename(path)
        return base.startswith(".") and base.endswith(".icloud")
    if platform == "win32" and win_attrs is not None:
        return bool(win_attrs & (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS))
    return False


def reveal_argv(verdict: Verdict, platform: str, *, exists: bool = True):
    """argv (sin shell) para mostrar en Finder/Explorador una ruta YA validada. None si no procede."""
    if not (verdict.ok and verdict.path and exists):
        return None
    p = verdict.path
    if p.startswith("-"):
        return None
    if platform == "darwin":
        return ["open", "-R", p]
    if platform == "win32":
        return ["explorer", "/select," + p]
    return ["xdg-open", os.path.dirname(p) or "/"]
