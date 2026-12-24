"""mcp/isolation_profiles.py — NEW-56: perfiles de aislamiento con nombre, asignables por servidor MCP y por herramienta.

Perfiles (lo que GARANTIZA cada uno depende del backend real, ver `effective()`):
  solo-lectura          sin red; no escribe nada (ni en su carpeta de trabajo); ve su carpeta propia en solo lectura.
  sin-red               sin red; escribe solo en su carpeta de trabajo propia.
  red-limitada          red solo hacia los dominios declarados; escribe solo en su carpeta propia. Filtrar por dominio
                        exige contenedor (red propia del contenedor): el aislamiento del SO no sabe filtrar dominios, así
                        que en «nativo» se NIEGA a arrancar en vez de abrir toda la red en silencio.
  escritura-en-carpeta  sin red; escribe en la carpeta del proyecto (ANDROMEDA_WORKSPACE) además de la propia.

Reglas comunes:
  - Cada componente tiene carpeta de trabajo PROPIA (`<datos>/components/<tipo>/<id>`, 0700): es su HOME y su directorio de
    trabajo. No se montan ni la carpeta personal ni sockets administrativos, y un componente no ve la carpeta de otro.
  - Sin variables heredadas: el proceso recibe solo PATH, LANG, HOME=<su carpeta> y lo que el conector declara (claves y
    `env` de su entrada). Nada más del entorno de Andromeda.
  - Persistente: las asignaciones se guardan en `<datos>/isolation_profiles.json` y se aplican en cada arranque.
  - Un perfil solo ESTRECHA: no concede permisos ni sustituye la aprobación de herramientas.
  - Si el backend no puede dar la garantía del perfil, el componente NO arranca y se dice por qué (falla cerrado).
  - AND-70: con `ANDROMEDA_EGRESS_PROXY=1` (por defecto desactivado) `red-limitada` también funciona en nativo SOLO con
    bubblewrap: el proceso sigue sin red y solo alcanza un proxy local con allowlist y registro (core/egress_proxy.py).
    Credenciales de git/API: `plan_mcp(..., grants=[egress_proxy.issue_scoped(...)])` añade solo esas variables, con caducidad.

No probado contra Docker, bubblewrap, Seatbelt ni AppContainer reales en esta entrega: las pruebas comprueban el argv que se
construye y el contrato, no el comportamiento del kernel.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from app.platform_support.fsutil import atomic_write_text

PROFILES: dict[str, dict] = {
    "solo-lectura": {"own_write": False, "workspace": None, "network": "none"},
    "sin-red": {"own_write": True, "workspace": None, "network": "none"},
    "red-limitada": {"own_write": True, "workspace": None, "network": "allowlist"},
    "escritura-en-carpeta": {"own_write": True, "workspace": "rw", "network": "none"},
}
KINDS = ("mcp", "tool")
# Herramientas nativas que lanzan procesos: son las únicas en las que el perfil se aplica al proceso. El resto de
# herramientas nativas corren dentro de Andromeda (leer/escribir archivos): sus límites los pone la política de permisos.
PROCESS_TOOLS = ("run_command",)                    # incluye run_command con background: true (agent/background.py)
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-/]{0,120}$")
_DOM = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_lock = threading.Lock()


class ProfileError(ValueError):
    pass


def _data_dir() -> Path:
    from app.platform_support import paths
    return paths.data_dir()


def _store() -> Path:
    return _data_dir() / "isolation_profiles.json"


def load() -> dict:
    try:
        d = json.loads(_store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    out = {k: {} for k in KINDS}
    for k in KINDS:
        for name, a in (d.get(k) or {}).items():
            if isinstance(a, dict) and a.get("profile") in PROFILES:
                out[k][str(name)] = {"profile": a["profile"], "domains": [x for x in a.get("domains") or [] if _DOM.match(str(x))]}
    return out


def assign(kind: str, name: str, profile: str | None, domains: list[str] | None = None) -> dict:
    """Asigna (o quita con profile=None) el perfil de un componente. Persistente."""
    if kind not in KINDS:
        raise ProfileError("tipo debe ser mcp o tool")
    if not _ID.match(str(name or "")):
        raise ProfileError("identificador de componente no válido")
    if profile is not None and profile not in PROFILES:
        raise ProfileError(f"perfil desconocido; válidos: {', '.join(PROFILES)}")
    doms = []
    for x in domains or []:
        x = str(x).strip().lower()
        if not _DOM.match(x):
            raise ProfileError(f"dominio no válido: {x[:60]}")
        doms.append(x)
    if profile == "red-limitada" and not doms:
        raise ProfileError("red-limitada necesita al menos un dominio declarado")
    if profile != "red-limitada" and doms:
        raise ProfileError("solo red-limitada admite dominios")
    with _lock:
        d = load()
        if profile is None:
            d[kind].pop(name, None)
        else:
            d[kind][name] = {"profile": profile, "domains": sorted(set(doms))}
        _store().parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(_store(), json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True))
    return d[kind].get(name) or {}


def get(kind: str, name: str, cfg: dict | None = None) -> dict | None:
    """Asignación vigente: la guardada por el usuario o, si no hay, la que declara la entrada del conector
    (`isolation_profile` en mcp_servers.yaml / importados del catálogo)."""
    a = load().get(kind, {}).get(name)
    if a:
        return a
    p = (cfg or {}).get("isolation_profile")
    if p in PROFILES:
        doms = [x for x in (cfg or {}).get("allowed_domains") or [] if _DOM.match(str(x))]
        return {"profile": p, "domains": doms}
    return None


def component_dir(kind: str, name: str, *, create: bool = True) -> Path:
    slug = re.sub(r"[^a-z0-9._-]+", "-", str(name).lower()).strip("-.")[:60] or "componente"
    p = _data_dir() / "components" / kind / slug
    if create:
        p.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass
    return p


def components_root() -> Path:
    return _data_dir() / "components"


def isolated_env(home: Path, declared: dict | None = None) -> dict:
    """Entorno SIN herencia: solo lo imprescindible + lo declarado por el conector (que ya filtra S16 en protocol)."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(home), "TMPDIR": str(home)}
    if os.name == "nt":
        env = {"PATH": os.environ.get("SystemRoot", r"C:\Windows") + r"\System32", "USERPROFILE": str(home),
               "TEMP": str(home), "TMP": str(home), "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")}
    for k, v in (declared or {}).items():
        env[str(k)] = str(v)
    return env


def effective(profile: str, backend: str | None, *, egress_proxy: bool = False) -> dict:
    """Qué se cumple de verdad con ESTE backend. backend: 'docker' (contenedor), o el `kind` del aislamiento del SO
    (bwrap | seatbelt | appcontainer | unshare | jobobject | none | off | wsl) o None si no se ha medido."""
    from app.execution import isolation
    p = PROFILES[profile]
    if backend == "docker":
        c = isolation.contract("container", network_allowed=p["network"] != "none")
        net_ok = True                                         # none → --network none; allowlist → red propia del contenedor
    else:
        c = isolation.contract(backend, network_allowed=False)
        net_ok = p["network"] == "none" and c["network"] == "bloqueada"
        if p["network"] == "allowlist" and egress_proxy and backend == "bwrap" and c["network"] == "bloqueada":
            net_ok = True                                    # AND-70: sin red propia; solo el socket del proxy con allowlist
    fs_ok = c["fs_write"] == "project"
    motivo = None
    if not fs_ok:
        motivo = f"el aislamiento «{backend or 'desconocido'}» no confina la escritura a la carpeta del componente"
    elif not net_ok:
        motivo = ("filtrar la red por dominio exige contenedor (docker/podman)" if p["network"] == "allowlist"
                  else f"el aislamiento «{backend or 'desconocido'}» no bloquea la red")
    nota = None
    if backend == "docker" and p["network"] == "allowlist":
        # Honestidad: el contenedor usa la red propia `<contenedor>-net`. Andromeda NO crea esa red ni su filtro de salida
        # por dominio: si no existe, docker no arranca el contenedor (falla cerrado); si existe, el filtro es el que tenga.
        nota = "el filtro por dominio depende de la red de docker «andromeda-mcp-<id>-net» y su proxy de salida, que Andromeda no crea"
    if backend == "bwrap" and p["network"] == "allowlist" and egress_proxy and motivo is None:
        nota = ("sin interfaz de red: solo el socket del proxy local (allowlist por nombre, DNS en el proxy, IP no públicas "
                "denegadas, registro por decisión). Un dominio permitido sigue siendo canal de salida de datos")
    return {"profile": profile, "backend": backend, "fs_confined": fs_ok, "network": p["network"],
            "network_enforced": net_ok, "ok": motivo is None, "reason": motivo, "note": nota}


def plan_mcp(server_id: str, cfg: dict, command: list[str], declared_env: dict, *, which=None,
             sandbox_info=None, grants: list | None = None, egress=None, bridge_python: str | None = None) -> dict | None:
    """Plan de arranque de un servidor MCP con perfil. None si no tiene perfil asignado.

    Devuelve {argv, env, cwd, cleanup, effective} o lanza ProfileError si el perfil no se puede garantizar (no arranca).
    AND-70: `grants` = `egress_proxy.ScopedGrant` (solo se añaden sus variables, y solo si su host está en los dominios del
    perfil); `egress` = proxy ya creado (si no, `egress_proxy.ensure_proxy`). En `plan["egress_proxy"]` va el proxy en uso
    (quien lance el proceso lo conserva vivo; se detiene con `egress_proxy.stop_all()`)."""
    a = get("mcp", server_id, cfg)
    if not a:
        return None
    import shutil
    from app.mcp import runtimes
    which = which or shutil.which
    perfil = a["profile"]
    p = PROFILES[perfil]
    home = component_dir("mcp", server_id)
    ws = os.environ.get("ANDROMEDA_WORKSPACE") if p["workspace"] else None
    env = isolated_env(home, declared_env)
    if runtimes.isolation_of(cfg) == "docker":
        _add_grants(env, grants, a["domains"], p)
        eff = effective(perfil, "docker")
        eng = runtimes.container_engine(which)
        if eng is None:
            raise ProfileError("el perfil pide contenedor y no hay docker ni podman")
        # Se monta SOLO la carpeta propia (o el proyecto, en escritura-en-carpeta): nunca la carpeta personal.
        dcfg = {**cfg, "network": "allowlist" if p["network"] == "allowlist" else "none",
                "write": (p["workspace"] == "rw") if ws else p["own_write"], "mounts": []}
        argv = runtimes.build_docker_argv(eng, server_id, dcfg, workspace=ws or str(home), write_approved=True,
                                          env_keys=sorted(declared_env))
        return {"argv": argv, "env": env, "cwd": str(home), "cleanup": runtimes.cleanup_argv(eng, server_id),
                "effective": eff, "domains": a["domains"]}
    from app.execution import sandbox
    from app.core import egress_proxy
    nativo_proxy = p["network"] == "allowlist" and egress_proxy.enabled()
    if p["network"] == "allowlist" and not nativo_proxy:
        raise ProfileError("«red-limitada» necesita contenedor (`runtime: docker` en el conector): el aislamiento del sistema no filtra dominios "
                           "(o activa ANDROMEDA_EGRESS_PROXY=1 para el proxy local con bubblewrap)")
    info = sandbox_info or sandbox.detect()
    if nativo_proxy and info.kind != "bwrap":
        raise ProfileError("«red-limitada» con proxy local solo está soportada con bubblewrap (Linux); "
                           f"con «{info.kind}» necesita contenedor")
    eff = effective(perfil, info.kind, egress_proxy=nativo_proxy)
    if not eff["ok"]:
        raise ProfileError(f"perfil «{perfil}» no garantizable: {eff['reason']}")
    _add_grants(env, grants, a["domains"], p)
    otros = [str(x) for x in components_root().glob("*/*") if x.resolve() != home.resolve()]
    raiz = Path(ws) if ws else home
    prox = None
    if nativo_proxy:
        prox = egress or egress_proxy.ensure_proxy(f"mcp:{server_id}", a["domains"])
    argv = sandbox.wrap_argv(list(command), raiz, info, network=False, read_only=not p["own_write"] and not ws,
                             deny_read=otros, extra_rw=[str(home)] if ws else None, home=str(home), clear_env=False,
                             egress_sock=prox.sock_path if prox else None, bridge_python=bridge_python)
    return {"argv": argv, "env": env, "cwd": str(home), "cleanup": [], "effective": eff, "domains": a["domains"],
            "egress_proxy": prox}


def _add_grants(env: dict, grants: list | None, domains: list[str], p: dict) -> None:
    """AND-70: añade al entorno mínimo SOLO las variables de credenciales de alcance estrecho, y solo si el perfil tiene
    salida (allowlist) y el host de la credencial está en sus dominios. Nunca copia el entorno de Andromeda."""
    for g in grants or ():
        if p["network"] != "allowlist":
            raise ProfileError("una credencial emitida solo se entrega a un perfil con red-limitada (sin red no podría usarse)")
        from app.core import egress_proxy
        if not egress_proxy.EgressPolicy(domains).check(g.host, 443)[0]:
            raise ProfileError("el host de la credencial no está entre los dominios permitidos del perfil")
        env.update(g.env())


def tool_network(name: str) -> bool | None:
    """Para herramientas que lanzan procesos: False si su perfil prohíbe red, None si no tiene perfil (manda la config)."""
    a = get("tool", name)
    if not a:
        return None
    return PROFILES[a["profile"]]["network"] != "none"


def tool_requires_sandbox(name: str) -> str | None:
    """Motivo para NO ejecutar si la herramienta tiene perfil y el sistema no puede garantizarlo; None si se puede."""
    a = get("tool", name)
    if not a:
        return None
    if PROFILES[a["profile"]]["network"] == "allowlist":
        return "«red-limitada» en una herramienta nativa exige contenedor; usa «sin-red» o un servidor MCP en docker"
    from app.execution import sandbox
    eff = effective(a["profile"], sandbox.detect().kind)
    return None if eff["ok"] else f"perfil «{a['profile']}»: {eff['reason']}"


def describe() -> dict:
    return {"profiles": [{"id": k, **v} for k, v in PROFILES.items()], "assignments": load(),
            "process_tools": list(PROCESS_TOOLS)}
