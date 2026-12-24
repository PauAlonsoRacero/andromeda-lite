"""code/env_profiles.py — PERFILES DE ENTORNO por carpeta de Andromeda Code (como los entornos de Claude Code en la nube, pero local).

Un perfil dice CÓMO se ejecutan los comandos del agente en una carpeta:
  · `runtime`: `local` (este ordenador, con el aislamiento del SO) o `container` (el contenedor Linux sin red de environments.py);
  · `network`: `inherit` (lo que diga el aislamiento/los ajustes) u `off` (sin red: si este equipo no puede aislar la red del
    comando, NO se ejecuta; mismo criterio que NEW-41);
  · `vars`: variables NO secretas para los comandos (p. ej. `NODE_ENV=test`). Las claves y tokens NO van aquí: se rechazan por
    nombre y por contenido (siguen en el llavero / credenciales con permiso, AND-70);
  · `setup`: órdenes de preparación (instalar dependencias…) que la PERSONA lanza con confirmación; su resultado queda guardado
    con la huella del guion: si el guion cambia, el perfil deja de estar «listo».

Se guardan en el directorio de datos (`code_env_profiles.json`), nunca en el repositorio: un repo clonado no puede cambiar
cómo se ejecutan los comandos. El agente no puede crear ni editar perfiles (no hay herramienta): solo usarlos.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

RUNTIMES = ("local", "container")
NETWORK = ("inherit", "off")
MAX_PROFILES = 12
MAX_VARS = 40
MAX_VAL = 2000
MAX_SETUP = 10
MAX_CMD = 500
SETUP_TIMEOUT_MAX = 600
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_KEY = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
# No se dejan pisar: rutas del sistema, cargadores dinámicos y variables que cambian qué código se ejecuta al arrancar.
_RESERVED = {"PATH", "HOME", "USER", "USERPROFILE", "SHELL", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "COMSPEC", "PATHEXT", "VIRTUAL_ENV",
             "PYTHONSTARTUP", "PYTHONHOME", "NODE_OPTIONS", "BASH_ENV", "ENV", "PROMPT_COMMAND", "GIT_SSH", "GIT_SSH_COMMAND",
             "GIT_EXEC_PATH", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "ANDROMEDA_SESSION_TOKEN"}
_RESERVED_PREFIX = ("LD_", "DYLD_", "ANDROMEDA_", "OLLAMA_")
_lock = threading.RLock()


class ProfileError(Exception):
    def __init__(self, code: str, status: int = 400, detail: str = ""):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail


_URL_CRED = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", re.I)     # usuario:contraseña dentro de una URL


def _looks_secret(value: str) -> bool:
    if _URL_CRED.search(value):
        return True
    from app.security.redact import find
    try:
        return bool(find(value))
    except Exception:                                   # noqa: BLE001 — el detector nunca tumba la validación: se trata como sospechoso
        return True


def validate(raw: dict) -> dict:
    """Perfil limpio o ProfileError(code, detail). Pura: no toca el disco."""
    if not isinstance(raw, dict):
        raise ProfileError("bad_profile")
    rt = str(raw.get("runtime") or "local")
    if rt not in RUNTIMES:
        raise ProfileError("bad_runtime")
    net = str(raw.get("network") or "inherit")
    if net not in NETWORK:
        raise ProfileError("bad_network")
    vars_in = raw.get("vars") or {}
    if isinstance(vars_in, str):                         # la interfaz manda «CLAVE=valor» por línea
        vars_in = parse_vars(vars_in)
    if not isinstance(vars_in, dict) or len(vars_in) > MAX_VARS:
        raise ProfileError("bad_vars")
    from app.platform_support.env import SENSITIVE
    vars_out: dict[str, str] = {}
    for k, v in vars_in.items():
        k = str(k).strip()
        v = "" if v is None else str(v)
        if not _KEY.match(k):
            raise ProfileError("bad_var_name", detail=k[:64])
        if k in _RESERVED or k.startswith(_RESERVED_PREFIX):
            raise ProfileError("reserved_var", detail=k)
        if SENSITIVE.search(k):
            raise ProfileError("secret_var", detail=k)
        if len(v) > MAX_VAL or any(c in v for c in "\x00\n\r"):
            raise ProfileError("bad_var_value", detail=k)
        if _looks_secret(v):
            raise ProfileError("secret_var", detail=k)
        vars_out[k] = v
    setup_in = raw.get("setup") or []
    if isinstance(setup_in, str):
        setup_in = [x for x in setup_in.splitlines() if x.strip() and not x.strip().startswith("#")]
    if not isinstance(setup_in, list) or len(setup_in) > MAX_SETUP:
        raise ProfileError("bad_setup")
    from app.execution.commands import assess_command, parse_command
    from app.execution.tools import ToolError
    setup_out: list[str] = []
    for line in setup_in:
        s = " ".join(str(line).split())
        if not s:
            continue
        if len(s) > MAX_CMD:
            raise ProfileError("bad_setup", detail=s[:60])
        try:
            argv = parse_command(s)
        except (ToolError, ValueError):
            raise ProfileError("bad_setup", detail=s[:60]) from None
        if not argv:
            continue
        v = assess_command(argv)
        if v.get("blocked"):
            raise ProfileError("blocked_setup", detail="; ".join(v["blocked"])[:200])
        setup_out.append(s)
    try:
        to = int(raw.get("setup_timeout") or 300)
    except (TypeError, ValueError):
        to = 300
    return {"runtime": rt, "network": net, "vars": vars_out, "setup": setup_out, "setup_timeout": max(10, min(SETUP_TIMEOUT_MAX, to)),
            "description": " ".join(str(raw.get("description") or "").split())[:200]}


def parse_vars(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" not in s:
            raise ProfileError("bad_var_name", detail=s[:64])
        k, v = s.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def setup_hash(p: dict) -> str:
    return hashlib.sha256(json.dumps([p.get("runtime"), p.get("setup")], ensure_ascii=False).encode()).hexdigest()[:16]


class ProfileStore:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "code_env_profiles.json"

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text
        atomic_write_text(self.path, json.dumps(d, ensure_ascii=False, indent=2))

    def folder(self, fid: str) -> dict:
        f = self._read().get(str(fid)) or {}
        return {"default": f.get("default") or "", "profiles": f.get("profiles") or {}}

    def get(self, fid: str, name: str) -> dict | None:
        p = self.folder(fid)["profiles"].get(name)
        return dict(p, name=name) if p else None

    def put(self, fid: str, name: str, raw: dict) -> dict:
        if not _NAME.match(str(name or "")):
            raise ProfileError("bad_name")
        clean = validate(raw)
        with _lock:
            d = self._read()
            f = d.setdefault(str(fid), {"default": "", "profiles": {}})
            profs = f.setdefault("profiles", {})
            if name not in profs and len(profs) >= MAX_PROFILES:
                raise ProfileError("too_many", 409)
            prev = profs.get(name) or {}
            clean["status"] = prev.get("status") if (prev.get("status") or {}).get("hash") == setup_hash(clean) else None
            clean["updated"] = time.time()
            profs[name] = clean
            if not f.get("default"):
                f["default"] = name
            self._write(d)
        return self.public(fid, name)

    def delete(self, fid: str, name: str) -> bool:
        with _lock:
            d = self._read()
            f = d.get(str(fid)) or {}
            if name not in (f.get("profiles") or {}):
                return False
            del f["profiles"][name]
            if f.get("default") == name:
                f["default"] = next(iter(f["profiles"]), "")
            self._write(d)
        return True

    def set_default(self, fid: str, name: str) -> None:
        with _lock:
            d = self._read()
            f = d.get(str(fid)) or {}
            if name and name not in (f.get("profiles") or {}):
                raise ProfileError("not_found", 404)
            f["default"] = name
            d[str(fid)] = f
            self._write(d)

    def set_status(self, fid: str, name: str, status: dict) -> None:
        with _lock:
            d = self._read()
            p = ((d.get(str(fid)) or {}).get("profiles") or {}).get(name)
            if p is None:
                raise ProfileError("not_found", 404)
            p["status"] = status
            self._write(d)

    def public(self, fid: str, name: str) -> dict:
        p = self.get(fid, name)
        if p is None:
            raise ProfileError("not_found", 404)
        st = p.get("status") or None
        h = setup_hash(p)
        p["ready"] = (not p["setup"]) or bool(st and st.get("hash") == h and st.get("ok"))
        p["setup_stale"] = bool(st and st.get("hash") != h)
        p["default"] = self.folder(fid)["default"] == name
        return p

    def resolve(self, fid: str, name: str | None) -> dict | None:
        """El perfil pedido o, si no se pide ninguno, el predeterminado de la carpeta (o None)."""
        n = name or self.folder(fid)["default"]
        return self.get(fid, n) if n else None


# ── aplicación a los comandos del agente ──────────────────────────────────────

def command_env(profile: dict | None, root: Path | None) -> dict[str, str]:
    """Variables EXTRA para un comando: las del perfil + venv/node_modules del propio proyecto (PATH delante)."""
    from app.execution.commands import minimal_env
    from app.execution import code_project_env as project_env
    out: dict[str, str] = {}
    if root is not None:
        out.update(project_env.env_overlay(Path(root), minimal_env().get("PATH", "")))
    for k, v in ((profile or {}).get("vars") or {}).items():
        if _KEY.match(k) and k not in _RESERVED and not k.startswith(_RESERVED_PREFIX):     # defensa en profundidad: el archivo pudo editarse a mano
            out[k] = v
    return out


def system_layer(profile: dict | None) -> str:
    if not profile:
        return ""
    nombres = ", ".join(sorted((profile.get("vars") or {}).keys())[:20]) or "ninguna"
    st = profile.get("status") or {}
    prep = "sin guion" if not profile.get("setup") else ("lista" if st.get("ok") and st.get("hash") == setup_hash(profile) else "SIN PREPARAR (pídeselo a la persona: Entornos → Preparar)")
    red = "SIN RED (no intentes descargar nada)" if profile.get("network") == "off" else "según los ajustes"
    return (f"ENTORNO DE EJECUCIÓN: perfil «{profile.get('name', '')}» · {profile.get('runtime', 'local')} · red {red} · "
            f"variables: {nombres} · preparación: {prep}.")


def run_setup(profile: dict, root: Path, runner=None) -> dict:
    """Ejecuta el guion de preparación en orden, parando en el primer fallo. Salida recortada y sin secretos.
    `runner(argv, provider, root, timeout, env)` se inyecta en pruebas; por defecto, el broker de entornos."""
    from app.execution.commands import parse_command
    from app.security.redact import mask_all
    if runner is None:
        runner = _broker_runner
    pasos, ok = [], True
    extra = command_env(profile, root)
    for line in profile.get("setup") or []:
        argv = parse_command(line)
        t0 = time.time()
        try:
            r = runner(argv, profile.get("runtime", "local"), root, float(profile.get("setup_timeout") or 300), extra)
        except Exception as exc:                        # noqa: BLE001 — se registra como fallo del paso
            r = {"exit_code": None, "output": f"{type(exc).__name__}: {getattr(exc, 'code', exc)}", "timeout": False}
        salida = mask_all(str(r.get("output") or ""))[-2000:]
        paso_ok = r.get("exit_code") == 0 and not r.get("timeout")
        pasos.append({"cmd": line, "exit_code": r.get("exit_code"), "timeout": bool(r.get("timeout")), "ms": int((time.time() - t0) * 1000),
                      "output": salida})
        if not paso_ok:
            ok = False
            break
    return {"ok": ok, "hash": setup_hash(profile), "at": time.time(), "steps": pasos}


def _broker_runner(argv, runtime, root, timeout, extra):
    from app.execution.code_env_provider import broker
    prov = "container" if runtime == "container" else "local"
    return broker().call(argv, provider=prov, root=root, needs_project=(prov == "local"), timeout=timeout,
                         env_extra={k: v for k, v in extra.items() if k != "PATH"}, long=True)


__all__ = ["NETWORK", "RUNTIMES", "ProfileError", "ProfileStore", "command_env", "parse_vars", "run_setup", "setup_hash",
           "system_layer", "validate"]
