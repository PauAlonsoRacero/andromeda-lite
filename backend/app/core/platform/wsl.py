"""core/platform/wsl.py — WSL como runtime opcional del gateway MCP (P31; solo Windows, desactivado por defecto).

Se activa por conector con `runtime: wsl` (y `distro`). El proceso se lanza como
  wsl.exe -d <distro> -- env -i PATH=<mínimo> HOME=/tmp LANG=C.UTF-8 <comando…>
(entorno MÍNIMO: nada del Windows del usuario entra en la distro) y las rutas del workspace se traducen.
`run` es inyectable para probar sin Windows.
"""
from __future__ import annotations

import os
import re
import subprocess  # nosec B404 — lista de argumentos fija, sin shell
from pathlib import Path, PureWindowsPath

MIN_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
_META = re.compile(r"[&|<>^%!`$;\n\r\"]")


def _decode(b: bytes) -> str:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in b[:20]:
        return b.decode("utf-16-le", "replace").replace("\ufeff", "")
    return b.decode("utf-8", "replace")


def detect(run=None) -> dict:
    """{available, distros[], default}. `wsl.exe -l -q` responde en UTF-16 LE."""
    if os.name != "nt" and run is None:
        return {"available": False, "distros": [], "default": None, "reason": "solo en Windows"}
    run = run or (lambda argv: subprocess.run(argv, capture_output=True, timeout=10))  # nosec B603
    try:
        r = run(["wsl.exe", "-l", "-q"])
    except (OSError, subprocess.TimeoutExpired):
        return {"available": False, "distros": [], "default": None, "reason": "wsl.exe no está"}
    if getattr(r, "returncode", 1) != 0:
        return {"available": False, "distros": [], "default": None, "reason": "WSL no está instalado o no tiene distros"}
    distros = [x.strip() for x in _decode(r.stdout).splitlines() if x.strip()]
    return {"available": bool(distros), "distros": distros, "default": distros[0] if distros else None}


def to_wsl_path(win: str) -> str:
    """C:\\Users\\pau\\proj → /mnt/c/Users/pau/proj (equivalente a `wslpath -u` con automount por defecto)."""
    p = PureWindowsPath(win)
    if not p.drive or not re.match(r"^[A-Za-z]:$", p.drive):
        raise ValueError(f"ruta de Windows no válida: {win}")
    return "/mnt/" + p.drive[0].lower() + "/" + "/".join(p.parts[1:])


def to_win_path(wsl: str) -> str:
    m = re.match(r"^/mnt/([a-z])(/.*)?$", wsl)
    if not m:
        raise ValueError(f"ruta WSL fuera de /mnt/<unidad>: {wsl}")
    return f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\")


def is_mirrored_networking(wslconfig_text: str | None = None) -> bool:
    if wslconfig_text is None:
        f = Path(os.environ.get("USERPROFILE", "")) / ".wslconfig"
        try:
            wslconfig_text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    return bool(re.search(r"(?im)^\s*networkingMode\s*=\s*mirrored\s*$", wslconfig_text or ""))


def build_argv(distro: str, command: list[str], *, workspace: str | None = None, extra_env: dict | None = None) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", distro or ""):
        raise ValueError("nombre de distro no válido")
    cmd = [to_wsl_path(c) if workspace and c.startswith(workspace) else c for c in command]
    envs = [f"{k}={v}" for k, v in (extra_env or {}).items() if re.fullmatch(r"[A-Z_][A-Z0-9_]*", k)]
    return ["wsl.exe", "-d", distro, "--", "env", "-i", f"PATH={MIN_PATH}", "HOME=/tmp", "LANG=C.UTF-8", *envs, *cmd]


def windows_cmd_shim(command: list[str]) -> list[str]:
    """Windows nativo: npx/npm resuelven a .cmd → hay que lanzarlos con cmd.exe /c. Cada argumento se valida: nada de
    metacaracteres de cmd (& | < > ^ % ! etc.), que permitirían inyectar órdenes."""
    for a in command:
        if _META.search(a):
            raise ValueError(f"argumento con metacaracteres no permitido: {a!r}")
    return ["cmd.exe", "/c", *command]


def windows_extra_path() -> list[str]:
    env = os.environ
    cand = [Path(env.get("ProgramFiles", r"C:\Program Files")) / "nodejs", Path(env.get("APPDATA", "")) / "npm",
            Path(env.get("LOCALAPPDATA", "")) / "Programs" / "Python", Path(env.get("USERPROFILE", "")) / ".local" / "bin"]
    return [str(c) for c in cand if str(c) and c.exists()]


def doctor(run=None, wslconfig_text: str | None = None) -> list[tuple[str, str, str]]:
    """Comprobaciones para `andromeda doctor` (P16): (estado, mensaje, sugerencia)."""
    d = detect(run)
    if not d["available"]:
        return [("ok", f"WSL: no disponible ({d.get('reason', '')}); los conectores usan el runtime nativo", "")]
    out = [("ok", f"WSL con distros: {', '.join(d['distros'])} (por defecto {d['default']})", "")]
    out.append(("ok", "WSL: red en modo mirrored", "") if is_mirrored_networking(wslconfig_text) else
               ("warn", "WSL: red en modo NAT", "Con NAT, 127.0.0.1 de WSL no es el de Windows: Ollama no se ve desde la distro."))
    return out
