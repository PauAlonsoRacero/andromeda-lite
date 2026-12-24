"""core/keybindings.py — CC-27: `keybindings.json` de la persona (`<datos>/keybindings.json`).

Es un PERFIL de teclas (`services/keymap.js`/`commands.js` lo validan y aplican en la interfaz): `{version:1, kind:'andromeda-keymap',
bindings:{<command_id>: ['Primary+K', …] | null}}`. «Primary» = ⌘ en macOS y Ctrl en Windows/Linux. El servidor solo guarda y comprueba la
FORMA (límites, ids, sintaxis de las teclas): la validación de reservadas/conflictos/ámbito y la regla «la aprobación de efectos
no tiene tecla» las hace el registro de comandos al importarlo. Un archivo no puede conceder permisos: son teclas, no instrucciones.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FILE = "keybindings.json"
MAX_BYTES = 32 * 1024
MAX_COMMANDS = 200
MAX_BINDINGS = 4
_ID = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9_-]+)+$")
_MODS = {"primary", "mod", "cmdorctrl", "commandorcontrol", "ctrl", "control", "meta", "cmd", "command", "win", "super", "alt", "option", "opt", "shift"}
_APPROVAL_HINT = re.compile(r"(^|\.)(approve|approval|allow|grant|permit)([._-]|$)", re.I)


def empty() -> dict:
    return {"version": 1, "kind": "andromeda-keymap", "bindings": {}}


def _binding_ok(b) -> bool:
    if not isinstance(b, str) or not b.strip() or len(b) > 40 or not b.isprintable():
        return False
    s = b.strip()
    key = "+" if s == "+" else ("+" if s.endswith("++") else s.rsplit("+", 1)[-1])
    head = "" if s == "+" else (s[:-2] if s.endswith("++") else (s.rsplit("+", 1)[0] if "+" in s else ""))
    if not key:
        return False
    mods = [m.strip().lower() for m in head.split("+")] if head else []
    return all(m in _MODS for m in mods) and len(set(mods)) == len(mods) and key.lower() not in _MODS


def validate(raw) -> tuple[dict, list[dict]]:
    """(perfil limpio, rechazos[{id, binding, reason}]). Lo inválido se descarta y se muestra; lo válido se conserva."""
    rej: list[dict] = []
    if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("bindings"), dict):
        return empty(), [{"id": None, "binding": None, "reason": "invalid-profile"}]
    clean: dict = {}
    for i, (cid, val) in enumerate(raw["bindings"].items()):
        if i >= MAX_COMMANDS:
            rej.append({"id": None, "binding": None, "reason": "too-many-commands"})
            break
        if not isinstance(cid, str) or not _ID.match(cid):
            rej.append({"id": str(cid)[:60], "binding": None, "reason": "bad-command-id"})
            continue
        if _APPROVAL_HINT.search(cid) and val:
            rej.append({"id": cid, "binding": None, "reason": "approval-no-key"})      # la aprobación nunca tiene tecla
            continue
        if val is None:
            clean[cid] = None
            continue
        if not isinstance(val, list):
            rej.append({"id": cid, "binding": None, "reason": "invalid"})
            continue
        ok: list[str] = []
        for b in val[:MAX_BINDINGS + 4]:
            if len(ok) >= MAX_BINDINGS:
                rej.append({"id": cid, "binding": str(b)[:40], "reason": "too-many-bindings"})
            elif _binding_ok(b):
                ok.append(b.strip())
            else:
                rej.append({"id": cid, "binding": str(b)[:40], "reason": "bad-binding"})
        clean[cid] = ok
    return {"version": 1, "kind": "andromeda-keymap", "bindings": clean}, rej


def load(data_dir: Path) -> dict:
    """{profile, rejected, exists}. Archivo ausente → perfil vacío (defaults). Enlaces simbólicos y archivos enormes no se leen."""
    f = Path(data_dir) / FILE
    try:
        if not f.is_file() or f.is_symlink():
            return {"profile": empty(), "rejected": [], "exists": False}
        if f.stat().st_size > MAX_BYTES:
            return {"profile": empty(), "rejected": [{"id": None, "binding": None, "reason": "too-big"}], "exists": True}
        prof, rej = validate(json.loads(f.read_text(encoding="utf-8")))
        return {"profile": prof, "rejected": rej, "exists": True}
    except (OSError, ValueError):
        return {"profile": empty(), "rejected": [{"id": None, "binding": None, "reason": "invalid-json"}], "exists": True}


def save(data_dir: Path, raw) -> dict:
    from app.platform_support.fsutil import atomic_write_json
    prof, rej = validate(raw)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_json(Path(data_dir) / FILE, prof, ensure_ascii=False, indent=1)
    return {"profile": prof, "rejected": rej, "exists": True}


def reset(data_dir: Path) -> bool:
    f = Path(data_dir) / FILE
    if f.is_file() and not f.is_symlink():
        f.unlink()
        return True
    return False
