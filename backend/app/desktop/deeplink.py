"""deeplink.py — PMN-030: validación de deep links, argumentos de segunda instancia y atajo global.

· `andromeda://open/<run|chat|project>/<id>` es el ÚNICO formato; sin query, fragmento, usuario, puerto ni segmentos extra.
  Resultado: `DeepLinkTarget` con `grants_approval=False` y `requires_confirmation=True`: lleva a una vista previa, nunca
  aprueba ni ejecuta. Los tokens no caben en el formato (ids ≤64 [A-Za-z0-9_-]).
· Argumentos de la 2ª instancia: ≤ MAX_ARGS, solo deep links o rutas de archivo confinadas a raíces concedidas (→ acción
  `preview_file`); cualquier `--opción` (p. ej. `--doc-worker`) se RECHAZA.
· Atajo global: opt-in, con modificador, sin combinaciones reservadas del SO ni conflicto con otro.
NO probado: registro del protocolo (Info.plist / registro de Windows), recepción de segunda instancia (pywebview 6.2.1 no tiene
API; hoy `desktop.py` solo detecta instancia por /api/health/instance), `RegisterHotKey`/Carbon: PROPUESTA PENDIENTE.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .pathsafe import check_path

SCHEME = "andromeda"
KINDS = ("run", "chat", "project")
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_LEN = 2048
MAX_ARGS = 4


@dataclass(frozen=True)
class DeepLinkTarget:
    kind: str
    id: str
    requires_confirmation: bool = True
    grants_approval: bool = False


def parse_deeplink(url) -> DeepLinkTarget | None:
    if not isinstance(url, str) or not url or len(url) > MAX_LEN or re.search(r"[\x00-\x20\x7f]", url):
        return None
    try:
        u = urlsplit(url)
        if u.scheme != SCHEME or u.netloc != "open" or u.query or u.fragment or u.username or u.password or u.port:
            return None
    except ValueError:
        return None
    parts = u.path.strip("/").split("/")
    if len(parts) != 2 or parts[0] not in KINDS or not _ID.match(parts[1]) or u.path.startswith("//"):
        return None
    return DeepLinkTarget(parts[0], parts[1])


def validate_second_instance_args(argv, *, platform: str, roots) -> tuple[list[dict], list[str]]:
    """→ (acciones tipadas, rechazos). Nunca produce una acción de aprobar/ejecutar."""
    actions, rejected = [], []
    args = list(argv or [])
    if len(args) > MAX_ARGS:
        rejected.append("too-many-args")
        args = args[:MAX_ARGS]
    for a in args:
        if not isinstance(a, str) or a.startswith("-"):
            rejected.append("option-not-allowed")
            continue
        if a.startswith(SCHEME + ":"):
            t = parse_deeplink(a)
            if t is None:
                rejected.append("bad-deeplink")
            else:
                actions.append({"action": "open_deeplink", "kind": t.kind, "id": t.id, "confirm": True})
            continue
        v = check_path(a, platform=platform, roots=roots)
        if v.ok:
            actions.append({"action": "preview_file", "path": v.path, "confirm": True})
        else:
            rejected.append("path:" + v.reason)
    return actions, rejected


_RESERVED = {
    "darwin": {"cmd+space", "cmd+tab", "cmd+q", "cmd+h", "cmd+m", "cmd+`", "cmd+option+esc", "ctrl+cmd+q", "cmd+shift+3", "cmd+shift+4", "cmd+shift+5"},
    "win32": {"win+l", "win+d", "win+tab", "alt+tab", "alt+f4", "ctrl+alt+delete", "ctrl+shift+escape", "win+r", "win+e", "win+space"},
    "linux": {"alt+tab", "alt+f4", "ctrl+alt+delete"},
}
_MODS = {"ctrl", "alt", "option", "shift", "cmd", "win", "meta"}


def validate_global_hotkey(binding: str, platform: str, *, enabled_opt_in: bool, taken=()) -> tuple[bool, str]:
    if not enabled_opt_in:
        return False, "not-opted-in"
    parts = [p.strip().lower() for p in str(binding or "").split("+") if p.strip()]
    if len(parts) < 2 or not all(p in _MODS for p in parts[:-1]) or parts[-1] in _MODS:
        return False, "needs-modifier-and-key"
    canon = "+".join(sorted(parts[:-1]) + [parts[-1]])
    reserved = {"+".join(sorted(r.split("+")[:-1]) + [r.split("+")[-1]]) for r in _RESERVED.get(platform, set())}
    if canon in reserved:
        return False, "os-reserved"
    if canon in {"+".join(sorted(t.lower().split("+")[:-1]) + [t.lower().split("+")[-1]]) for t in taken}:
        return False, "conflict"
    return True, ""
