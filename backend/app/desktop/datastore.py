"""datastore.py — PMN-029: ubicaciones, permisos, temporales y avisos de secretos.

· `harden_dir` (en core/paths.py, stdlib) fija 0o700 en el directorio de datos (hallazgo S-04). Aquí: `private_tmp_dir`,
  `cleanup_stale_tmp` (solo dentro del tmp PROPIO, sin seguir enlaces), `secret_notice` (aviso si las claves caen a archivo en
  claro), `redact_argv` (ningún token en línea de comandos/log) y `contains_canary`.
· En Windows `chmod` no da permisos reales: el aviso lo dice; no se afirma protección por ACL.
NO probado: Keychain / Credential Manager reales (el backend `keyring` empaquetado en PyInstaller), DPAPI, otra cuenta del SO,
desinstalador. `core/credentials.py` NO se ha modificado: solo guarda metadatos (accounts.json) y se verifica con canario.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

_SECRET_FLAG = re.compile(r"^(--?(?:api[-_]?key|token|secret|password|passwd|authorization|bearer|key))(=|$)", re.I)
_SECRET_VALUE = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{8,}|xox[bap]-[A-Za-z0-9\-]{8,}|Bearer\s+\S{8,})")


def private_tmp_dir(data_dir: str | Path) -> Path:
    d = Path(data_dir) / "tmp"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    from app.platform_support.paths import harden_dir
    harden_dir(d)
    return d


def cleanup_stale_tmp(tmp_dir: str | Path, *, max_age_s: float = 86400.0, now: float | None = None) -> int:
    """Borra entradas viejas SOLO dentro de `tmp_dir`. No sigue symlinks (los desenlaza sin tocar el destino) ni sale del directorio."""
    base = Path(tmp_dir)
    if not base.is_dir() or base.is_symlink():
        return 0
    now = time.time() if now is None else now
    n = 0
    for e in base.iterdir():
        try:
            st = e.lstat()
            if now - st.st_mtime < max_age_s:
                continue
            if e.is_symlink() or e.is_file():
                e.unlink()
            elif e.is_dir():
                shutil.rmtree(e, ignore_errors=True)
            n += 1
        except OSError:
            continue
    return n


def secret_notice(protection: dict, platform: str) -> dict:
    """`protection` = salida de mcp.secrets_store.protection(). Devuelve el aviso a mostrar: nunca callar una caída a archivo."""
    mode = (protection or {}).get("mode", "file")
    plaintext = mode in ("file", "mixed")
    return {"mode": mode, "plaintext_fallback": plaintext, "level": "warn" if plaintext else "ok",
            "key": "pmn.secret_plaintext" if plaintext else "pmn.secret_keyring",
            "windows_acl_not_applied": plaintext and platform == "win32", "backend": (protection or {}).get("backend", "")}


def redact_argv(argv: list[str]) -> list[str]:
    out, redact_next = [], False
    for a in argv:
        if redact_next:
            out.append("[REDACTADO]")
            redact_next = False
            continue
        m = _SECRET_FLAG.match(a)
        if m:
            if m.group(2) == "=":
                out.append(m.group(1) + "=[REDACTADO]")
            else:
                out.append(a)
                redact_next = True
            continue
        out.append(_SECRET_VALUE.sub("[REDACTADO]", a))
    return out


def contains_canary(text: str, canaries) -> bool:
    return any(c and c in text for c in canaries)
