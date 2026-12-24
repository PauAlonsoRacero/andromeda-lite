"""Plugins (paquetes de skills + comandos + conectores), como en Claude. Ver app/plugins.py.

GET    /api/plugins                    catálogo: Andromeda + 78 de Anthropic incluidos + los instalados por el usuario
GET    /api/plugins/directory          plugins de terceros del marketplace de Claude (se instalan bajo demanda) + categorías
GET    /api/plugins/{id}               detalle para la ficha (Resumen · Contenido · Skills · Conectores)
GET    /api/plugins/{id}/file?path=    un archivo del plugin (pestaña Contenido), solo texto y dentro de su carpeta
POST   /api/plugins/{id}               {enabled, modes}: activar / desactivar y en qué modo (chat, code o ambos). Al activar un plugin
                                       `strict` se pasa su prueba de humo; si falla, 422 {error_key: err.plugin_smoke, smoke} y sigue apagado
POST   /api/plugins/install            {id}: clona un plugin del directorio en <datos>/plugins/ (sin ejecutar nada suyo)
DELETE /api/plugins/{id}               desinstala un plugin instalado por el usuario (los incluidos solo se desactivan)
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app import plugins as pl

router = APIRouter(prefix="/api/plugins", tags=["plugins"])
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
DIRECTORY = ROOT / "config" / "claude_directory.json"
TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".py", ".js", ".ts", ".sh", ".toml", ".html", ".css", ".xml", ".xsd",
            ".csv", ".ini", ".cfg", ".mjs", ".tsx", ".jsx", ""}
MAX_TREE = 600
MAX_FILE = 400_000


def plugins_dir(request: Request) -> Path:
    d = getattr(request.app.state, "plugins_dir", None)
    if d:
        return Path(d)
    reg = getattr(request.app.state, "skill_registry", None)
    return Path(reg.skills_dir).parent / "plugins" if reg is not None else Path("config/plugins")


def data_dir(request: Request) -> Path:
    return Path(getattr(request.app.state.settings, "memory_db_path", "data/memory.db")).parent


def _catalog(request: Request) -> list[dict]:
    return pl.catalog(plugins_dir(request), pl.user_plugins_dir(data_dir(request)))


def _directory() -> dict:
    try:
        return json.loads(DIRECTORY.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return {"plugins": [], "connectors": [], "categories": {}}


def _reload(request: Request) -> int:
    pl.invalidar_huella()
    reg = getattr(request.app.state, "skill_registry", None)
    return reg.set_extra_dirs(pl.enabled_skill_dirs(plugins_dir(request), data_dir(request))) if reg is not None else 0


@router.get("")
async def list_plugins(request: Request) -> JSONResponse:
    st = pl.load_state(data_dir(request))
    cats = _directory().get("categories") or {}
    out = []
    for p in pl.offered(_catalog(request), st):
        s = st.get(p["id"]) or {}
        out.append({**{k: v for k, v in p.items() if k != "dir"}, "enabled": pl.is_enabled(p, st),
                    "active_modes": s.get("modes") or p["modes"], "category_label": cats.get(p["category"], p["category"])})
    return JSONResponse({"plugins": out, "categories": cats})


@router.get("/directory")
async def directory(request: Request) -> JSONResponse:
    d = _directory()
    have = {p["id"] for p in _catalog(request)}
    from app import marketplaces as mk
    propios = [{**p, "installed": p["id"] in have} for p in mk.MarketplaceStore(data_dir(request)).entries()]
    return JSONResponse({"categories": d.get("categories") or {},
                         "plugins": [{**p, "installed": p["id"] in have} for p in d.get("plugins") or []] + propios,
                         "note": d.get("note", "")})


def _mk_fetcher(request: Request):
    from app import marketplaces as mk
    return getattr(request.app.state, "marketplace_fetcher", None) or mk.default_fetcher


@router.get("/marketplaces")
async def marketplaces_list(request: Request) -> JSONResponse:
    """ECO-04: marketplaces del usuario (solo lectura de un JSON; nunca se ejecuta nada del índice)."""
    from app import marketplaces as mk
    return JSONResponse({"marketplaces": mk.MarketplaceStore(data_dir(request)).list()})


@router.post("/marketplaces")
async def marketplaces_add(request: Request) -> JSONResponse:
    from app import marketplaces as mk
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "el cuerpo debe ser un objeto con «url»")
    try:
        row = await mk.MarketplaceStore(data_dir(request)).add(str(body.get("url") or ""), _mk_fetcher(request))
    except mk.MarketplaceError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:                                     # noqa: BLE001 — red, SSRF bloqueado, tamaño
        raise HTTPException(502, f"no se pudo leer el marketplace: {str(e)[:160]}") from e
    return JSONResponse(row)


@router.post("/marketplaces/{mid}/refresh")
async def marketplaces_refresh(mid: str, request: Request) -> JSONResponse:
    from app import marketplaces as mk
    try:
        return JSONResponse(await mk.MarketplaceStore(data_dir(request)).refresh(mid, _mk_fetcher(request)))
    except mk.MarketplaceError as e:
        raise HTTPException(404, str(e)) from e


@router.delete("/marketplaces/{mid}")
async def marketplaces_remove(mid: str, request: Request) -> JSONResponse:
    from app import marketplaces as mk
    if not mk.MarketplaceStore(data_dir(request)).remove(mid):
        raise HTTPException(404, "marketplace desconocido")
    return JSONResponse({"success": True})


def _tree(base: Path) -> list[str]:
    out = []
    for p in sorted(base.rglob("*")):
        if p.is_file() and not any(x.startswith(".git") for x in p.relative_to(base).parts):
            out.append(p.relative_to(base).as_posix())
            if len(out) >= MAX_TREE:
                break
    return out


def _skill_desc(md: Path) -> str:
    try:
        raw = md.read_text(encoding="utf-8")
    except OSError:
        return ""
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            import yaml
            try:
                m = yaml.safe_load(parts[1]) or {}
                if isinstance(m, dict):
                    return " ".join(str(m.get("description") or "").split())
            except Exception:                                  # noqa: BLE001
                pass
            raw = parts[2]
    return next((x.strip("# ").strip() for x in raw.splitlines() if x.strip()), "")


def _connector_status(request: Request, sid: str, cfg: dict) -> str:
    """añadido | no añadido. «Añadido» = el id o la URL ya está en el catálogo MCP de Andromeda."""
    try:
        import yaml
        cat = yaml.safe_load((ROOT / "config" / "mcp_servers.yaml").read_text(encoding="utf-8")) or {}
        servers = cat.get("servers", cat) if isinstance(cat, dict) else {}
        items = servers.items() if isinstance(servers, dict) else [(s.get("id"), s) for s in servers if isinstance(s, dict)]
        url = cfg.get("url") or ""
        for k, v in items:
            if k == sid or (url and url in json.dumps(v)):
                return "añadido"
    except Exception:                                          # noqa: BLE001
        pass
    return "no añadido"


@router.get("/styles")
async def plugin_styles(request: Request) -> JSONResponse:
    """ECO-07: estilos de salida de los plugins instalados para el selector (aprobados = elegibles). No activa nada ni lee fuera de output-styles/."""
    from app.skills import compat
    plugs = [(p["id"], p.get("name") or p["id"], Path(p["dir"])) for p in _catalog(request) if p.get("dir")]
    return JSONResponse({"styles": compat.list_styles(plugs, data_dir(request)), "max_approved": compat.MAX_STYLES_APPROVED,
                         "max_chars": compat.MAX_STYLE})


@router.get("/{plugin_id}")
async def plugin_detail(plugin_id: str, request: Request) -> JSONResponse:
    cat = {p["id"]: p for p in _catalog(request)}
    if plugin_id not in cat:
        raise HTTPException(404, "plugin desconocido")
    p = cat[plugin_id]
    base = Path(p["dir"])
    st = pl.load_state(data_dir(request))
    readme = ""
    for name in ("README.md", "readme.md", "README"):
        if (base / name).exists():
            readme = (base / name).read_text(encoding="utf-8", errors="replace")[:MAX_FILE]
            break
    skills = [{"id": s, "kind": "skill", "description": _skill_desc(base / "skills" / s / "SKILL.md")} for s in p["skills"]]
    skills += [{"id": c, "kind": "command", "description": _skill_desc(base / "commands" / f"{c}.md")} for c in p.get("commands", [])]
    servers = pl.mcp_servers(base)
    conns = [{"id": sid, "type": cfg.get("type") or ("stdio" if cfg.get("command") else ""), "url": cfg.get("url") or "",
              "status": "bloqueado" if sid in (p.get("blocked_connectors") or []) else _connector_status(request, sid, cfg)}
             for sid, cfg in sorted(servers.items())]
    if p["format"] == "andromeda":
        conns = [{"id": c, "type": "", "url": "", "status": _connector_status(request, c, {})} for c in p["connectors"]]
    s = st.get(plugin_id) or {}
    return JSONResponse({**{k: v for k, v in p.items() if k != "dir"}, "enabled": pl.is_enabled(p, st),
                         "active_modes": s.get("modes") or p["modes"], "readme": readme, "files": _tree(base),
                         "skills_detail": skills, "connectors_detail": conns,
                         "category_label": (_directory().get("categories") or {}).get(p["category"], p["category"])})


def _plugin_or_404(request: Request, plugin_id: str) -> dict:
    p = next((x for x in _catalog(request) if x["id"] == plugin_id), None)
    if not p:
        raise HTTPException(404, "plugin desconocido")
    return p


@router.get("/{plugin_id}/compat")
async def plugin_compat(plugin_id: str, request: Request) -> JSONResponse:
    """ECO-07: informe de compatibilidad por componente (soportado, mapeado, apagado, no portable). No activa nada."""
    from app.skills import compat
    p = _plugin_or_404(request, plugin_id)
    return JSONResponse(compat.report(Path(p["dir"]), plugin_id, data_dir(request)))


@router.post("/{plugin_id}/compat/stage")
async def plugin_compat_stage(plugin_id: str, request: Request) -> JSONResponse:
    from app.skills import compat
    p = _plugin_or_404(request, plugin_id)
    return JSONResponse(compat.stage(Path(p["dir"]), plugin_id, data_dir(request)))


@router.post("/{plugin_id}/compat/{action}")
async def plugin_compat_set(plugin_id: str, action: str, request: Request) -> JSONResponse:
    from app.skills import compat
    if action not in ("approve", "revoke"):
        raise HTTPException(404, "acción desconocida")
    _plugin_or_404(request, plugin_id)
    body = await request.json()
    res = (compat.approve if action == "approve" else compat.revoke)(plugin_id, str(body.get("kind") or ""), str(body.get("name") or ""), data_dir(request))
    if not res["ok"]:
        raise HTTPException(400, res["error"])
    return JSONResponse(res)


@router.get("/{plugin_id}/file")
async def plugin_file(plugin_id: str, path: str, request: Request) -> JSONResponse:
    cat = {p["id"]: p for p in _catalog(request)}
    if plugin_id not in cat:
        raise HTTPException(404, "plugin desconocido")
    base = Path(cat[plugin_id]["dir"]).resolve()
    f = (base / path).resolve()
    if base not in f.parents or not f.is_file():
        raise HTTPException(404, "archivo fuera del plugin o inexistente")
    if f.suffix.lower() not in TEXT_EXT or f.stat().st_size > MAX_FILE:
        return JSONResponse({"path": path, "binary": True, "size": f.stat().st_size})
    return JSONResponse({"path": path, "binary": False, "content": f.read_text(encoding="utf-8", errors="replace")})


_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


def _valid_ref(ref: str) -> bool:
    """SEC-10: una rama/etiqueta no puede empezar por guion (se leería como opción de git) ni subir con `..`."""
    return bool(_REF_RE.match(ref)) and ".." not in ref and not ref.endswith((".lock", "/"))


def _valid_subpath(path: str) -> str | None:
    """SEC-10: subcarpeta del repo normalizada y DENTRO de él. Devuelve la forma normalizada o None si no vale."""
    import posixpath
    if not path or path.startswith(("-", "/", "\\")) or "\\" in path or ":" in path:
        return None
    norm = posixpath.normpath(path)
    if norm in (".", "") or norm.startswith("..") or "/../" in f"/{norm}/":
        return None
    return norm


def _git_env(git: str) -> dict[str, str]:
    """Entorno mínimo para git en las tres plataformas (nunca os.environ entero): sin preguntas, sin configuración del
    sistema ni del usuario (HOME temporal) y con las variables que Windows necesita para arrancar procesos."""
    import os
    import sys
    import tempfile
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ASKPASS": "", "SSH_ASKPASS": "",
           "GIT_CONFIG_GLOBAL": os.devnull, "HOME": tempfile.gettempdir(), "LC_ALL": "C"}
    dirs = [str(Path(git).parent)]
    if sys.platform == "win32":
        sysroot = os.environ.get("SYSTEMROOT", r"C:\Windows")
        dirs.append(str(Path(sysroot) / "System32"))
        for k in ("SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "PATHEXT"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        env["USERPROFILE"] = env["HOME"]
    else:
        dirs += ["/usr/bin", "/bin"]
    env["PATH"] = os.pathsep.join(dict.fromkeys(dirs))
    return env


def _procedencia(root: Path, url: str, ref: str, path: str, commit: str) -> dict:
    """SEC-10 paso 3: origen, commit y sha256 de cada archivo copiado."""
    import hashlib
    archivos = {}
    for f in sorted(root.rglob("*")):
        if f.is_file() and not f.is_symlink() and ".git" not in f.relative_to(root).parts:
            archivos[f.relative_to(root).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return {"origin": url, "ref": ref or None, "path": path or None, "commit": commit or None,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "files": archivos}


def _escanea(root: Path) -> dict:
    """SEC-10 paso 1: escáner de skills sobre TODO el plugin, sin ejecutar nada. Hooks y .mcp.json cuentan como código."""
    from app.skills import scanner
    from app.skills.spec import is_script
    found = []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or ".git" in f.relative_to(root).parts:
            continue
        rel = f.relative_to(root).as_posix()
        codigo = is_script(rel) or rel.startswith("hooks/") or rel in (".mcp.json", "hooks/hooks.json")
        found += scanner.scan_path(f, rel, script=codigo)          # N4-010: stat + lectura acotada, nunca el archivo entero
    return scanner.summarize(found)


# ── SSRF en el clonado (4-dic, ola 6): la URL del plugin se valida con la política de red antes de lanzar git ──────────────
class _OrigenPrivado(Exception):
    pass


def url_clonado_problem(url: str) -> str | None:
    """Motivo por el que `url` no se puede clonar, o None. Pura (sin DNS): solo https, sin credenciales, sin `ext::`/`file:`, sin opciones
    de git (`--upload-pack`), sin hosts privados, loopback, link-local ni de metadatos (formas numéricas y DNS comodín incluidas)."""
    from urllib.parse import urlsplit
    from app.security import netpolicy
    if not isinstance(url, str) or not url or url != url.strip() or url.startswith("-"):
        return "URL vacía o con forma de opción"
    if any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        return "la URL contiene espacios, caracteres de control o barras invertidas"
    low = url.lower()
    if "::" in url.split("//", 1)[0] or low.startswith(("ext:", "file:", "fd:", "ssh:", "git:", "http:", "ftp:")):
        return "solo se admite https"
    if not low.startswith("https://"):
        return "solo se admite https"
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port                                           # noqa: B018 — ValueError si el puerto no es válido
    except ValueError:
        return "URL mal formada"
    if not host:
        return "URL sin host"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "la URL no puede llevar credenciales"
    if netpolicy._is_metadata(host) or netpolicy._is_private_literal(host):
        return "el host es privado, loopback o de metadatos"
    if "." not in host.strip("[]") and netpolicy._ip_of(host) is None:
        return "host sin dominio (nombre interno)"
    try:
        netpolicy.policy.guard("plugin-clone", url, "git clone")
    except netpolicy.OfflineError as exc:
        return str(exc)
    return None


async def _host_publico(url: str) -> None:
    """Resolución DNS del host: si CUALQUIER dirección es no global (rebinding a 127.0.0.1, 10.x, 169.254.169.254…), se rechaza.
    Si no resuelve, no se rechaza aquí (git fallará). Límite honesto: git vuelve a resolver el nombre al conectar."""
    import ipaddress
    import socket
    from urllib.parse import urlsplit
    host = urlsplit(url).hostname or ""
    try:
        ipaddress.ip_address(host.strip("[]"))
        return                                               # literal: ya validado por url_clonado_problem
    except ValueError:
        pass
    try:
        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), timeout=5)
    except (OSError, asyncio.TimeoutError):
        return
    for info in infos:
        a = ipaddress.ip_address(info[4][0].split("%")[0])
        a = getattr(a, "ipv4_mapped", None) or a
        if not a.is_global or a.is_multicast:
            raise _OrigenPrivado(f"«{host}» resuelve a una dirección no pública ({a})")


@router.post("/install")
async def install(request: Request) -> JSONResponse:
    """Clona el plugin del directorio (git, solo https). No ejecuta scripts ni hooks del plugin: solo se leen sus skills,
    comandos y conectores. La licencia es la del autor: se muestra en la ficha.
    SEC-10: valida `ref` y `path`, git con entorno mínimo, symlinks como texto, escaneo ANTES de copiar, procedencia con
    sha256 por archivo y cuarentena (instalado pero apagado, con aprobación expresa para activarlo) si hay hallazgos altos.
    El plugin entra SIEMPRE desactivado; sus servidores MCP solo se listan y sus hooks no se ejecutan nunca."""
    body = await request.json()
    pid = str(body.get("id") or "")
    mk_id = str(body.get("marketplace") or "")
    if mk_id:                                                  # ECO-04: plugin de un marketplace registrado por el usuario
        from app import marketplaces as mk
        entry = mk.MarketplaceStore(data_dir(request)).entry(mk_id, pid)
    else:
        entry = next((p for p in _directory().get("plugins") or [] if p["id"] == pid), None)
    if not entry:
        raise HTTPException(404, "no está en el directorio")
    src = entry.get("source") or {}
    url = str(src.get("url") or "")
    if (problema := url_clonado_problem(url)):
        raise HTTPException(400, f"origen del plugin no permitido: {problema}")
    try:
        await _host_publico(url)
    except _OrigenPrivado as exc:
        raise HTTPException(400, f"origen del plugin no permitido: {exc}") from exc
    ref = str(src.get("ref") or "")
    if ref and not _valid_ref(ref):
        raise HTTPException(400, "referencia de git no válida")
    sub = ""
    if src.get("path"):
        sub = _valid_subpath(str(src["path"])) or ""
        if not sub:
            raise HTTPException(400, "ruta del plugin fuera del repositorio")
    from app.execution.cli_runner import which
    git = which("git")
    if not git:
        raise HTTPException(503, "falta git para instalar plugins")
    dest_root = pl.user_plugins_dir(data_dir(request))
    dest_root.mkdir(parents=True, exist_ok=True)
    tmp = dest_root / f".tmp-{pid}"
    shutil.rmtree(tmp, ignore_errors=True)
    seguro = ["-c", "core.symlinks=false", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
              "-c", "http.followRedirects=false",          # SSRF (4-dic): un redirect del servidor no puede saltar a una IP privada/metadatos
              "-c", "core.hooksPath=" + str(tmp / ".no-hooks")]
    args = [git, *seguro, "clone", "--depth", "1", "--filter=blob:none", "--no-recurse-submodules"]
    if ref:
        args += ["--branch", ref]
    if sub:
        args += ["--sparse"]
    args += ["--", url, str(tmp)]
    env = _git_env(git)

    async def _git(*a: str, cwd: Path | None = None) -> tuple[int, str]:
        p = await asyncio.create_subprocess_exec(*a, cwd=str(cwd) if cwd else None, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, env=env)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), timeout=120)
        except asyncio.TimeoutError:
            p.kill()
            return 124, "tiempo agotado"
        return p.returncode or 0, out.decode("utf-8", "replace")[-800:]
    code, out = await _git(*args)
    if code == 0 and sub:
        code, out = await _git(git, *seguro, "sparse-checkout", "set", "--", sub, cwd=tmp)
    if code != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(502, f"git falló: {out}")
    _c, commit = await _git(git, "rev-parse", "HEAD", cwd=tmp)
    commit = commit.strip() if _c == 0 and re.fullmatch(r"[0-9a-f]{40,64}\s*", commit or "") else ""
    root = ((tmp / sub) if sub else tmp).resolve()
    if tmp.resolve() not in (root, *root.parents) or not (root / ".claude-plugin" / "plugin.json").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, "el origen no tiene .claude-plugin/plugin.json")
    for f in root.rglob("*"):                      # con core.symlinks=false no debería haber ninguno: si lo hay, fuera
        if f.is_symlink():
            shutil.rmtree(tmp, ignore_errors=True)
            raise HTTPException(422, "el plugin contiene enlaces simbólicos: no se instala")
    escaneo = _escanea(root)
    integ = pl.verify_plugin_integrity(root, data_dir(request))   # NEW-60: procedencia, nunca permisos
    if integ["status"] in ("revoked", "invalid"):
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, f"plugin rechazado ({integ['status']}): " + "; ".join(integ["problems"][:3]))
    cuarentena = escaneo["high"] > 0                       # una firma válida NO levanta la cuarentena ni el apagado inicial
    dest = dest_root / pid
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(root, dest, ignore=shutil.ignore_patterns(".git"), symlinks=True)
    shutil.rmtree(tmp, ignore_errors=True)
    (dest / ".claude-plugin" / "andromeda.json").write_text(json.dumps({
        "source": "marketplace" if mk_id else "directorio", "marketplace": mk_id or None, "modes": ["chat", "code"], "category": entry.get("category") or "other",
        "license": "ver LICENSE del autor", "upstream": url + (f" ({sub})" if sub else ""),
        "quarantine": cuarentena, "scan_high": escaneo["high"],
        "integrity": {k: integ[k] for k in ("status", "publisher", "key_id")}}, ensure_ascii=False, indent=1), encoding="utf-8")
    (dest / ".claude-plugin" / "andromeda-provenance.json").write_text(
        json.dumps(_procedencia(dest, url, ref, sub, commit), ensure_ascii=False, indent=1), encoding="utf-8")
    st = pl.load_state(data_dir(request))
    st[pid] = {"enabled": False, "modes": (st.get(pid) or {}).get("modes") or ["chat", "code"]}   # entra apagado
    pl.save_state(data_dir(request), st)
    return JSONResponse({"success": True, "id": pid, "enabled": False, "quarantine": cuarentena, "scan": escaneo, "integrity": integ,
                         "commit": commit or None, "skills_loaded": _reload(request)})


@router.delete("/{plugin_id}")
async def uninstall(plugin_id: str, request: Request) -> JSONResponse:
    root = pl.user_plugins_dir(data_dir(request)).resolve()
    d = root / plugin_id
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", plugin_id)
            or d.is_symlink() or not d.is_dir() or d.resolve().parent != root):
        raise HTTPException(404, "solo se desinstalan plugins instalados por ti; los incluidos se desactivan")
    shutil.rmtree(d)
    st = pl.load_state(data_dir(request))
    st.pop(plugin_id, None)
    pl.save_state(data_dir(request), st)
    return JSONResponse({"success": True, "skills_loaded": _reload(request)})


def _en_cuarentena(plugin: dict) -> bool:
    try:
        return bool(json.loads((Path(plugin["dir"]) / ".claude-plugin" / "andromeda.json").read_text(encoding="utf-8")).get("quarantine"))
    except (OSError, ValueError):
        return False


@router.post("/{plugin_id}")
async def set_plugin(plugin_id: str, request: Request) -> JSONResponse:
    """Body: {"enabled": bool, "modes": ["chat"] | ["code"] | ["chat","code"]}. Recarga el registro de skills."""
    body = await request.json()
    cat = {p["id"]: p for p in _catalog(request)}
    if plugin_id not in cat:
        raise HTTPException(404, "plugin desconocido")
    st = pl.load_state(data_dir(request))
    prev = st.get(plugin_id) or {}
    if body.get("enabled") is True and _en_cuarentena(cat[plugin_id]) and body.get("approve_quarantine") is not True:
        # SEC-10: un plugin con hallazgos altos solo se activa con aprobación específica, no con el interruptor normal
        return JSONResponse(status_code=409, content={"error_key": "err.plugin_quarantine", "quarantine": True})
    modes = [m for m in (body.get("modes") or prev.get("modes") or cat[plugin_id]["modes"]) if m in pl.MODES] or list(pl.MODES)
    enabled = bool(body["enabled"]) if "enabled" in body else pl.is_enabled(cat[plugin_id], st)
    prueba = None
    if enabled and cat[plugin_id].get("strict") and not pl.is_enabled(cat[plugin_id], st):
        from app import plugin_smoke                           # 1.2: al encenderlo se comprueba que funciona; si no, sigue apagado
        prueba = await asyncio.to_thread(plugin_smoke.run, cat[plugin_id])
        if not prueba["ok"]:
            return JSONResponse(status_code=422, content={"error_key": "err.plugin_smoke", "smoke": prueba})
    st[plugin_id] = {"enabled": enabled, "modes": modes}
    pl.save_state(data_dir(request), st)
    return JSONResponse({"success": True, "plugin": plugin_id, **st[plugin_id], "skills_loaded": _reload(request),
                         **({"smoke": prueba} if prueba else {})})
