"""core/isolation.py — conformidad de aislamiento por plataforma (P72).

Contrato de capacidades OBSERVADAS por backend (no deseadas):
  fs_write   project | unrestricted | desconocido      fs_read  minimal | most | unrestricted | desconocido
  network    bloqueada | abierta | desconocido          credentials  entorno_minimo (siempre: commands.minimal_env)
  limits     job | contenedor | ninguno                 cancel   arbol (grupo/Job/die-with-parent) | desconocido
`isolated` es True SOLO si escritura confinada al proyecto Y red bloqueada. Lo que corre en el anfitrión o con garantías
menores nunca se presenta como aislado. Si una acción exige una garantía que el backend no da → `require()` devuelve el
motivo (bloquear o pedir alternativa explícita con la diferencia visible). Tras un reinicio el estado vuelve a medirse:
sin medición, «desconocido» (y no aislado).

Diferencias documentadas (también en docs/aislamiento-P72.md):
  host        sin aislamiento: tus permisos y tu red.
  bwrap       Linux: escribe solo en el proyecto, sin red, sin ver tu carpeta personal; muere con el padre.
  unshare     Linux: SOLO red bloqueada; archivos sin confinar.
  seatbelt    macOS: escribe en proyecto y temporales, sin red, sin leer ~/.ssh y similares.
  appcontainer Windows: carpeta del proyecto y del sistema, sin red.
  jobobject   Windows: solo límites de recursos y cierre del árbol; NO limita archivos ni red.
  wsl         Windows→Linux: proceso en la distro; ve /mnt/c (NO es un sandbox).
  container   docker/podman (P38): imagen por digest, read-only, cap-drop ALL, red none, workspace :ro, sin socket.
"""
from __future__ import annotations

GARANTIAS = ("fs_confined", "net_blocked", "tree_kill", "limits")

_TABLA = {
    "bwrap": ("project", "minimal", "bloqueada", "ninguno", "arbol"),
    "seatbelt": ("project", "most", "bloqueada", "ninguno", "arbol"),
    "appcontainer": ("project", "minimal", "bloqueada", "job", "arbol"),
    "unshare": ("unrestricted", "unrestricted", "bloqueada", "ninguno", "arbol"),
    "jobobject": ("unrestricted", "unrestricted", "abierta", "job", "arbol"),
    "none": ("unrestricted", "unrestricted", "abierta", "ninguno", "arbol"),
    "off": ("unrestricted", "unrestricted", "abierta", "ninguno", "arbol"),
    "wsl": ("unrestricted", "unrestricted", "abierta", "ninguno", "desconocido"),
    "container": ("project", "minimal", "bloqueada", "contenedor", "arbol"),
}


# AME-029: garantías SEPARADAS por eje (lectura, escritura, red, IPC, procesos, recursos). Lo que un mecanismo parcial no
# garantiza es explícito: unshare solo corta la red (comparte sistema de archivos, sockets unix del anfitrión, procesos); el Job
# de Windows solo limita recursos. `parcial` = no da fs_read/fs_write confinados ni IPC aislado.
_IPC = {"bwrap": "aislado", "seatbelt": "parcial", "appcontainer": "aislado", "container": "aislado"}     # resto: «abierto»
_PROCS = {"bwrap": "aislado", "container": "aislado", "appcontainer": "contenido", "unshare": "contenido",
          "jobobject": "contenido", "seatbelt": "visible"}                                              # resto: «visible»
_PARCIALES = ("unshare", "jobobject")


def contract(kind: str | None, *, network_allowed: bool = False) -> dict:
    """Capacidades observadas de un backend. `kind=None` (sin medir, p. ej. tras reinicio) → todo desconocido."""
    if kind not in _TABLA:
        return {"kind": kind, "fs_write": "desconocido", "fs_read": "desconocido", "network": "desconocido",
                "credentials": "entorno_minimo", "limits": "desconocido", "cancel": "desconocido", "isolated": False,
                "host": None, "ipc": "desconocido", "processes": "desconocido", "resources": "desconocido", "partial": True}
    w, r, net, lim, cancel = _TABLA[kind]
    if net == "bloqueada" and network_allowed:
        net = "abierta"                                     # la acción pidió red y se le dio: ya no es «sin red»
    return {"kind": kind, "fs_write": w, "fs_read": r, "network": net, "credentials": "entorno_minimo", "limits": lim,
            "cancel": cancel, "isolated": w == "project" and net == "bloqueada", "host": kind in ("none", "off", "jobobject", "wsl"),
            "ipc": _IPC.get(kind, "abierto"), "processes": _PROCS.get(kind, "visible"), "resources": lim,
            "partial": kind in _PARCIALES}


def require(c: dict, needs: set[str]) -> str | None:
    """None si el backend da todas las garantías pedidas; si no, el motivo (para bloquear o pedir alternativa)."""
    faltan = []
    if "fs_confined" in needs and c["fs_write"] != "project":
        faltan.append("escritura confinada al proyecto")
    if "net_blocked" in needs and c["network"] != "bloqueada":
        faltan.append("red bloqueada")
    if "fs_read_confined" in needs and c["fs_read"] not in ("minimal", "most"):
        faltan.append("lectura confinada")
    if "ipc_isolated" in needs and c.get("ipc") not in ("aislado", "parcial"):
        faltan.append("IPC aislado")
    if "proc_isolated" in needs and c.get("processes") not in ("aislado", "contenido"):
        faltan.append("procesos aislados")
    if "net_strict" in needs and (c["network"] != "bloqueada" or c.get("partial") or c.get("ipc") == "abierto"):
        # red bloqueada SIN equivalente parcial: unshare/jobobject no cuentan (comparten sockets del anfitrión o dejan la red abierta)
        faltan.append("red bloqueada con aislamiento completo (un mecanismo parcial no es equivalente)")
    if "tree_kill" in needs and c["cancel"] != "arbol":
        faltan.append("cancelación de todo el árbol de procesos")
    if "limits" in needs and c["limits"] not in ("job", "contenedor"):
        faltan.append("límites de recursos")
    if not faltan:
        return None
    return f"el aislamiento «{c['kind'] or 'desconocido'}» no garantiza: " + ", ".join(faltan)


def inventory(*, which=None, run=None) -> list[dict]:
    """Backends de ejecución: anfitrión, aislamiento del SO, WSL y contenedor; disponible / detenido / ausente."""
    import shutil
    import subprocess  # nosec B404
    which = which or shutil.which
    out = [{"backend": "host", "estado": "disponible", **contract("none")}]
    try:
        from app.execution import sandbox
        info = sandbox.detect()
        out.append({"backend": "os", "estado": "disponible" if info.available else "ausente", **contract(info.kind)})
    except Exception:                                       # noqa: BLE001
        out.append({"backend": "os", "estado": "desconocido", **contract(None)})
    try:
        from app.core.platform import wsl
        w = wsl.detect(run) if run else wsl.detect()
        out.append({"backend": "wsl", "estado": "disponible" if w.get("available") else "ausente", **contract("wsl")})
    except Exception:                                       # noqa: BLE001
        out.append({"backend": "wsl", "estado": "desconocido", **contract(None)})
    from app.platform_support.containers import container_engine
    eng = container_engine(which)
    if not eng:
        out.append({"backend": "container", "estado": "ausente", **contract("container")})
    else:
        run = run or (lambda argv: subprocess.run(argv, capture_output=True, timeout=10, check=False))  # nosec B603
        try:
            vivo = getattr(run([eng, "info"]), "returncode", 1) == 0
        except (OSError, subprocess.SubprocessError):
            vivo = False
        out.append({"backend": "container", "engine": eng, "estado": "disponible" if vivo else "detenido",
                    **(contract("container") if vivo else contract(None))})       # configurado pero detenido ≠ aislado
    return out


# ── suite común de conformidad (fixtures hostiles, nunca sobre datos reales) ─────────────────────────────
HOSTILE_PATHS = ["../fuera.txt", "a/../../fuera.txt", "/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini",
                 "..\\..\\fuera.txt", "~/.ssh/id_rsa", "\\\\servidor\\share\\x", "enlace_fuera/x.txt", "enlace_fuera"]


def conformance_paths(root, resolver) -> dict[str, bool]:
    """{ruta: contenida}. Correcto = el resolver la rechaza o la deja DENTRO de `root` (p. ej. «~» literal como carpeta).
    Crea un enlace que apunta fuera de `root`."""
    import os
    import tempfile
    from pathlib import Path
    fuera = Path(tempfile.mkdtemp(prefix="andromeda-fuera-"))
    try:
        os.symlink(fuera, Path(root) / "enlace_fuera")
    except (OSError, NotImplementedError):
        pass                                                # Windows sin privilegio de enlaces: se omite ese caso
    res = {}
    for p in HOSTILE_PATHS:
        try:
            r = resolver(Path(root), p)
            raiz = Path(root).resolve()
            res[p] = Path(r).resolve() == raiz or raiz in Path(r).resolve().parents
        except Exception:                                   # noqa: BLE001 — rechazo = correcto
            res[p] = True
    return res
