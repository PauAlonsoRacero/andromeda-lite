"""mcp/runtimes.py — runtimes opcionales del gateway MCP: docker/podman (P38) y wsl (P31). Desactivados por defecto:
solo se usan si el conector lo pide con `runtime:` en mcp_servers.yaml.

Docker: cada servidor en su contenedor con imagen fijada por DIGEST, --read-only, --cap-drop ALL, no-new-privileges,
--pids-limit 128, --memory 512m, --cpus 1, usuario no root, workspace en :ro salvo escritura aprobada, --network none salvo
`network: allowlist` (red propia), y los secretos como `-e NOMBRE` (el valor solo va en el entorno del proceso docker de
ESE servidor). Limpieza al desconectar (kill + rm). Riesgo documentado: el socket de Docker equivale a root en el host,
así que NUNCA se monta dentro del contenedor (se rechaza cualquier montaje que lo incluya).
"""
from __future__ import annotations

import re
import logging
import shutil

from app.platform_support.containers import container_engine as container_engine

IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]+)?@sha256:[0-9a-f]{64}$")
_PROHIBIDOS = ("docker.sock", "/var/run/docker", "podman.sock", "/run/podman")


class RuntimeError_(ValueError):
    pass



def container_name(server_id: str) -> str:
    return "andromeda-mcp-" + re.sub(r"[^a-z0-9-]", "-", server_id.lower())[:40]


def build_docker_argv(engine: str, server_id: str, cfg: dict, *, workspace: str | None, write_approved: bool = False,
                      env_keys: list[str] | None = None) -> list[str]:
    image = str(cfg.get("image") or "")
    if not IMAGE_RE.match(image):
        raise RuntimeError_("la imagen debe ir fijada por digest: nombre@sha256:<64 hex>")
    for m in cfg.get("mounts") or []:
        if any(p in str(m) for p in _PROHIBIDOS):
            raise RuntimeError_("montar el socket de Docker/Podman da root en el host: no se permite")
    net = cfg.get("network", "none")
    argv = [engine, "run", "-i", "--rm", "--name", container_name(server_id), "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--pids-limit", "128", "--memory", "512m", "--cpus", "1",
            "--user", "65534:65534", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m"]  # nosec B108 — /tmp DENTRO del contenedor (tmpfs propio)
    argv += ["--network", "none"] if net != "allowlist" else ["--network", f"{container_name(server_id)}-net"]
    if workspace:
        modo = "rw" if (cfg.get("write") and write_approved) else "ro"
        argv += ["-v", f"{workspace}:/workspace:{modo}", "-w", "/workspace"]
    for k in env_keys or []:
        if re.fullmatch(r"[A-Z_][A-Z0-9_]*", k):
            argv += ["-e", k]                               # sin valor: lo toma del entorno del proceso docker
    argv.append(image)
    argv += [str(a) for a in cfg.get("args") or []]
    return argv


def cleanup_argv(engine: str, server_id: str) -> list[list[str]]:
    n = container_name(server_id)
    return [[engine, "kill", n], [engine, "rm", "-f", n]]


logger = logging.getLogger("andromeda.mcp.runtimes")

# CORE-02 (G-001): `runtime` es SOLO el aislamiento del proceso. La dependencia que el conector necesita instalada
# (Node.js para npx, uv para uvx) va en `needs`. Los catálogos antiguos escribían `runtime: node|python`; se aceptan
# como `needs` para no romper los archivos de mcp_servers.yaml que el usuario tenga copiados o editados.
ISOLATIONS = ("native", "docker", "wsl")
_LEGACY_NEEDS = {"node": "node", "python": "uv", "uv": "uv"}
_avisado_legacy: set[str] = set()


def isolation_of(cfg: dict) -> str:
    """Aislamiento pedido por el conector. Un valor antiguo de dependencia (node/python/uv) cuenta como native."""
    rt = str(cfg.get("runtime") or "native")
    if rt in _LEGACY_NEEDS:
        if rt not in _avisado_legacy:
            _avisado_legacy.add(rt)
            logger.warning(f"MCP: `runtime: {rt}` es el formato antiguo; usa `needs: {_LEGACY_NEEDS[rt]}` (runtime solo admite {', '.join(ISOLATIONS)})")
        return "native"
    return rt


def needs_of(cfg: dict) -> str | None:
    """Dependencia que debe estar instalada para lanzar el conector: 'node', 'uv' o None."""
    declarado = cfg.get("needs")
    if declarado:
        return str(declarado)
    rt = str(cfg.get("runtime") or "")
    if rt in _LEGACY_NEEDS:
        return _LEGACY_NEEDS[rt]
    from app.mcp.runtime_installer import runtime_for_command
    return runtime_for_command(list(cfg.get("command") or []))


def public_requirement(cfg: dict) -> dict:
    """Lo que la interfaz muestra del conector. `runtime` conserva la etiqueta que ya leía MCPPanel (node | python)."""
    n = needs_of(cfg)
    return {"needs": n, "runtime": {"uv": "python", "node": "node"}.get(n or "", ""), "isolation": isolation_of(cfg)}


def wrap(cfg: dict, server_id: str, command: list[str], *, workspace: str | None, env_keys: list[str] | None = None,
         which=shutil.which) -> tuple[list[str], list[list[str]]]:
    """(argv a lanzar, órdenes de limpieza). runtime: native (defecto) | docker | wsl."""
    rt = isolation_of(cfg)
    if rt == "native":
        return command, []
    if rt == "docker":
        eng = container_engine(which)
        if eng is None:
            raise RuntimeError_("runtime docker pedido pero no hay docker ni podman")
        return build_docker_argv(eng, server_id, cfg, workspace=workspace, write_approved=bool(cfg.get("write_approved")),
                                 env_keys=env_keys), cleanup_argv(eng, server_id)
    if rt == "wsl":
        from app.core.platform import wsl
        return wsl.build_argv(str(cfg.get("distro") or "andromeda-sandbox"), command, workspace=workspace), []
    raise RuntimeError_(f"runtime desconocido: {rt}")
