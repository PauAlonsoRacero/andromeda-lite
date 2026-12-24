"""core/security_settings.py — ajustes de seguridad por ámbitos y modo estricto (P48).

Ámbitos, de más a menos confianza: **managed** (archivo del administrador, opcional) > **usuario** > **proyecto**.
Reglas de fusión:
  · listas: unión; un `deny` en cualquier ámbito gana siempre;
  · SOLO managed y usuario pueden AFLOJAR. Un ajuste de proyecto no puede: desactivar el sandbox, activar
    `allow_unsandboxed_retry`, desactivar `fail_if_unavailable`, ampliar `network.allowed_domains`, subir el modo de red,
    añadir `mask`, quitar `deny`, añadir `excluded_commands`, ni relajar `permissions.mode`. Lo ignorado se informa.
  · si managed exige sandbox, nadie lo apaga.
  · Modo estricto (`fail_if_unavailable`): sin aislamiento disponible no se ejecuta código (lo aplica `agent/sandbox`).
  · Al pasar a `permissions.mode` = auto|never se descartan las reglas `allow` amplias (intérpretes con comodín,
    `run_command`, instaladores) y se devuelve cuáles.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import copy
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULTS: dict = {
    "sandbox": {"enabled": True, "mode": "regular", "allow_unsandboxed_retry": False, "fail_if_unavailable": True,
                "filesystem": {"allow_write": [], "deny_write": [], "deny_read": [], "allow_read": []},
                "network": {"allowed_domains": [], "denied_domains": [], "mode": "off"}},
    "permissions": {"mode": "accept_edits", "allow": [], "ask": [], "deny": []},   # como hasta ahora: crear y editar sí (con versiones), lo arriesgado pregunta
    "credentials": {"files": [], "env_vars": [], "scrub_subprocess_env": True},
    "excluded_commands": [],
}
_MODES = ("never", "manual", "accept_edits", "auto")          # de más estricto a más permisivo
_NET = ("off", "allowlist", "on")
_BROAD = re.compile(r"^(run_command|bash|shell|exec)\b|^(python3?|node|ruby|perl|sh|bash|zsh|pwsh|powershell)\b.*\*|"
                    r"(pip|npm|uv|brew|apt|cargo)\s+install", re.I)


@dataclass
class Resolved:
    settings: dict
    origin: dict = field(default_factory=dict)      # "sandbox.enabled" -> "managed" | "usuario" | "proyecto" | "defecto"
    ignored: list[str] = field(default_factory=list)  # ajustes del proyecto que intentaban aflojar
    locked: set = field(default_factory=set)          # claves forzadas por managed


def _read(path: Path | None) -> dict:
    if not path:
        return {}
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def managed_path() -> Path | None:
    p = os.environ.get("ANDROMEDA_MANAGED_SECURITY")
    if p:
        return Path(p)
    for c in ("/Library/Application Support/Andromeda/managed-security.json", "/etc/andromeda/managed-security.json",
              os.path.join(os.environ.get("PROGRAMDATA", "C:\\ProgramData"), "Andromeda", "managed-security.json")):
        if os.path.isfile(c):
            return Path(c)
    return None


def user_path() -> Path:
    return _paths.data_dir() / "security.json"


def _get(d: dict, key: str):
    for k in key.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _set(d: dict, key: str, value) -> None:
    ks = key.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = value


_BOOLS_ESTRICTOS = {"sandbox.enabled": True, "sandbox.fail_if_unavailable": True, "credentials.scrub_subprocess_env": True,
                    "sandbox.allow_unsandboxed_retry": False}       # valor «seguro» de cada booleano
_LISTAS_RESTRICTIVAS = ("sandbox.filesystem.deny_write", "sandbox.filesystem.deny_read", "sandbox.network.denied_domains",
                        "permissions.deny", "permissions.ask")
_LISTAS_AMPLIADORAS = ("sandbox.filesystem.allow_write", "sandbox.filesystem.allow_read",
                       "sandbox.network.allowed_domains", "permissions.allow", "excluded_commands")


def resolve(project: dict | None = None, user: dict | None = None, managed: dict | None = None) -> Resolved:
    scopes = [("managed", managed or {}), ("usuario", user or {}), ("proyecto", project or {})]
    out = copy.deepcopy(DEFAULTS)
    r = Resolved(settings=out)
    for key in _BOOLS_ESTRICTOS:
        r.origin[key] = "defecto"
    # 1) booleanos: managed y usuario fijan; el proyecto solo puede ir hacia lo seguro
    for key, seguro in _BOOLS_ESTRICTOS.items():
        valor, origen = _get(DEFAULTS, key), "defecto"
        for nombre, sc in scopes:
            v = _get(sc, key)
            if v is None:
                continue
            if nombre == "proyecto" and bool(v) != seguro and valor == seguro:
                r.ignored.append(f"{key}={v} (proyecto no puede aflojarlo)")
                continue
            if key in r.locked and nombre != "managed":
                if bool(v) != valor:
                    r.ignored.append(f"{key}={v} ({nombre}; forzado por el administrador)")
                continue
            valor, origen = bool(v), nombre
            if nombre == "managed":
                r.locked.add(key)
        _set(out, key, valor)
        r.origin[key] = origen
    # 2) modos ordenados: el proyecto solo puede endurecer
    for key, orden in (("permissions.mode", _MODES), ("sandbox.network.mode", _NET)):
        valor = _get(DEFAULTS, key)
        for nombre, sc in scopes:
            v = _get(sc, key)
            if v not in orden:
                continue
            if key in r.locked:
                if v != valor:
                    r.ignored.append(f"{key}={v} ({nombre}; forzado por el administrador)")
                continue
            if nombre == "proyecto" and orden.index(v) > orden.index(valor):
                r.ignored.append(f"{key}={v} (proyecto no puede aflojarlo)")
                continue
            valor = v
            r.origin[key] = nombre
            if nombre == "managed":
                r.locked.add(key)
        _set(out, key, valor)
    # 3) listas: restrictivas = unión de todos; ampliadoras = solo managed/usuario
    for key in _LISTAS_RESTRICTIVAS:
        _set(out, key, sorted({x for _, sc in scopes for x in (_get(sc, key) or []) if isinstance(x, str)}))
    for key in _LISTAS_AMPLIADORAS:
        vals = set()
        for nombre, sc in scopes:
            extra = [x for x in (_get(sc, key) or []) if isinstance(x, str)]
            if nombre == "proyecto" and extra:
                r.ignored.append(f"{key} += {extra} (proyecto no puede ampliarlo)")
                continue
            vals.update(extra)
        _set(out, key, sorted(vals))
    # 4) credenciales: deny se une; mask solo desde ámbitos de confianza
    for key in ("credentials.files", "credentials.env_vars"):
        merged: dict[str, str] = {}
        for nombre, sc in scopes:
            for item in _get(sc, key) or []:
                if not isinstance(item, dict):
                    continue
                k = item.get("path") or item.get("name")
                modo = item.get("mode")
                if not k or modo not in ("deny", "mask"):
                    continue
                if modo == "mask" and nombre == "proyecto":
                    r.ignored.append(f"{key}: mask de {k} (proyecto no puede añadir mask)")
                    continue
                if merged.get(k) == "deny":
                    continue                                    # deny gana
                merged[k] = modo
        _set(out, key, [{"path" if key.endswith("files") else "name": k, "mode": m} for k, m in sorted(merged.items())])
    # 5) un deny gana: lo que esté en deny no puede estar en allow
    deny = set(_get(out, "permissions.deny"))
    _set(out, "permissions.allow", [a for a in _get(out, "permissions.allow") if a not in deny])
    if _get(out, "permissions.mode") in ("auto", "never"):
        _set(out, "permissions.allow", drop_broad(_get(out, "permissions.allow"), r))
    return r


def drop_broad(allow: list[str], r: Resolved | None = None) -> list[str]:
    keep = []
    for a in allow:
        if _BROAD.search(a):
            if r is not None:
                r.ignored.append(f"permissions.allow: «{a}» descartada (regla amplia en modo automático)")
        else:
            keep.append(a)
    return keep


def load(project_root: Path | str | None = None) -> Resolved:
    proyecto = _read(Path(project_root) / ".andromeda" / "security.json") if project_root else {}
    return resolve(proyecto, _read(user_path()), _read(managed_path()))
