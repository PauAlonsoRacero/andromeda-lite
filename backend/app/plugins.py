"""plugins.py — Plugins de Andromeda: paquetes de skills + conectores recomendados, como los de Claude (07/11/2026).

Un plugin es una carpeta `config/plugins/<id>/` con `plugin.yaml` y, opcional, `skills/<skill>/SKILL.md`:

    id: desarrollo-web
    name: Desarrollo web
    description: …
    modes: [chat, code]          # dónde actúan sus skills (sin el campo → ambos)
    connectors: [playwright]     # ids de config/mcp_servers.yaml que el plugin recomienda (no se activan solos: pueden pedir claves)
    cli: [git]                   # perfiles de config/cli_profiles que usa

También lee el FORMATO DE PLUGIN DE CLAUDE tal cual (07/11): `.claude-plugin/plugin.json`, `skills/*/SKILL.md`,
`commands/*.md` (comandos /nombre), `.mcp.json` (conectores) y README.md. Así se incluyen los 78 plugins de Anthropic
(config/plugins/claude/, ver scripts/import_claude_catalog.py) y los que el usuario instale (<datos>/plugins/).

Activar un plugin hace que sus skills entren en el registro (y en el modo o modos elegidos). El estado de cada usuario vive en
<datos>/plugins_state.json; los conectores siguen activándose en «Conectores» porque pueden necesitar claves o una sesión.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import yaml

from app.platform_support.fastyaml import safe_load as _fast_safe_load

_lock = threading.Lock()
MODES = ("chat", "code")
_ERRORS: list[dict] = []                                      # N4-011: candidatos rechazados en el último catalog()


class PluginSpecError(ValueError):
    """Un plugin mal tipado: se rechaza ESE candidato, nunca se rellena con valores más permisivos."""


def catalog_errors() -> list[dict]:
    """Plugins rechazados por el último `catalog()` ({dir, error}); visibles para la UI y los diagnósticos."""
    with _lock:
        return [dict(e) for e in _ERRORS]


def _str_list(v, campo: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise PluginSpecError(f"«{campo}» debe ser una lista de textos")
    return list(v)


def _modes(v) -> list[str]:
    """Campo ausente → ambos modos (contrato documentado). Presente: lista no vacía de modos conocidos o error."""
    if v is None:
        return list(MODES)
    lst = _str_list(v, "modes")
    if not lst or any(m not in MODES for m in lst):
        raise PluginSpecError(f"«modes» debe ser una lista no vacía de {list(MODES)}")
    return lst


def _bool(v, campo: str) -> bool:
    if v is None:
        return False
    if not isinstance(v, bool):                                # «false» (texto) o 0 no son booleanos: no se interpretan
        raise PluginSpecError(f"«{campo}» debe ser true o false")
    return v


def _txt(v, campo: str, default: str = "") -> str:
    if v is None or v == "":
        return default
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise PluginSpecError(f"«{campo}» debe ser un texto")
    return str(v)


def _read_json(f: Path) -> dict:
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                          # noqa: BLE001
        return {}


def mcp_servers(plugin_dir: Path) -> dict:
    d = _read_json(Path(plugin_dir) / ".mcp.json")
    d = d.get("mcpServers", d)
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


MCP_LOCK = "claude-mcp.lock.json"                              # 1.2: hash del .mcp.json de cada plugin incluido, junto a claude/


def mcp_hash(plugin_dir: Path) -> str:
    """sha256 del contenido (JSON canónico: los finales de línea o el sangrado no cuentan)."""
    import hashlib

    from app.skills.integrity import canonical
    return hashlib.sha256(canonical(_read_json(Path(plugin_dir) / ".mcp.json"))).hexdigest()


# Archivos que Andromeda escribe en el plugin al instalarlo: no forman parte de lo que firmó el autor.
_PLUGIN_LOCAL = frozenset({".claude-plugin/andromeda.json", ".claude-plugin/andromeda-provenance.json"})


def verify_plugin_integrity(root: Path, data: Path, name: str | None = None) -> dict:
    """NEW-60: `andromeda-plugin.json` (bloque integrity/signature, mismo formato que paquetes y skills) frente a los archivos
    del plugin (sin .git ni lo que escribe Andromeda). Sin manifiesto: «unsigned» (se instala como siempre, apagado)."""
    import hashlib

    from app.skills import integrity
    m, err = integrity.read_manifest_from_folder(root)
    if err:
        return {"status": "invalid", "problems": [err], "publisher": None, "key_id": None}
    archivos = {}
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root).as_posix()
        if (f.is_file() and not f.is_symlink() and ".git" not in f.relative_to(root).parts
                and rel != integrity.MANIFEST_FILE and rel not in _PLUGIN_LOCAL):
            archivos[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return integrity.verify(m, archivos, integrity.TrustStore(data), name=name)


def mcp_policy(plugin_dir: Path, plugin_id: str, origin: str, *, plugins_dir: Path | None, data_dir: Path | None) -> dict:
    """HF 1.2: ¿se pueden ofrecer los servidores del `.mcp.json` de este plugin? {status, allowed, reason}.
      none      no trae .mcp.json
      sealed    plugin incluido cuyo .mcp.json coincide con el del lock que se distribuye con la app
      signed    plugin instalado con firma válida de un editor de confianza (integrity «verified»; cubre todos sus archivos)
      tampered  incluido, pero el archivo no coincide con el lock, o firma inválida
      unsigned  sin firma de confianza → sus servidores se muestran bloqueados y no se ofrecen
    Cerrado por defecto: un lock ausente o ilegible bloquea. Permitir no arranca nada: cada conector sigue pidiendo su aprobación."""
    if not (Path(plugin_dir) / ".mcp.json").exists():
        return {"status": "none", "allowed": True, "reason": ""}
    if origin == "incluido":
        lock = _read_json(Path(plugins_dir) / MCP_LOCK).get("plugins") if plugins_dir else None
        esperado = lock.get(plugin_id) if isinstance(lock, dict) else None
        if esperado and esperado == mcp_hash(plugin_dir):
            return {"status": "sealed", "allowed": True, "reason": ""}
        return {"status": "tampered" if esperado else "unsigned", "allowed": False,
                "reason": "el .mcp.json no coincide con el que se distribuye con Andromeda" if esperado else "el .mcp.json no está en el registro de Andromeda"}
    integ = verify_plugin_integrity(Path(plugin_dir), Path(data_dir)) if data_dir else {"status": "unsigned"}
    if integ["status"] == "verified":
        return {"status": "signed", "allowed": True, "reason": ""}
    malo = integ["status"] in ("invalid", "revoked")
    return {"status": "tampered" if malo else "unsigned", "allowed": False,
            "reason": f"firma no válida ({integ['status']})" if malo else "sin firma de un editor de confianza"}


def _claude_plugin(sub: Path, origin: str, plugins_dir: Path | None = None, data_dir: Path | None = None) -> dict | None:
    meta = _read_json(sub / ".claude-plugin" / "plugin.json")
    if not meta.get("name"):
        return None
    extra = _read_json(sub / ".claude-plugin" / "andromeda.json")
    skills_dir, cmd_dir = sub / "skills", sub / "commands"
    skills = sorted(p.name for p in skills_dir.iterdir() if (p / "SKILL.md").exists()) if skills_dir.exists() else []
    commands = sorted(p.stem for p in cmd_dir.glob("*.md")) if cmd_dir.exists() else []
    modes = _modes(extra.get("modes"))
    author = meta.get("author") or {}
    pid = _txt(meta["name"], "name")
    servidores = sorted(mcp_servers(sub))
    pol = mcp_policy(sub, pid, origin, plugins_dir=plugins_dir, data_dir=data_dir)
    return {"id": pid, "name": _txt(meta.get("displayName"), "displayName", pid), "description": _txt(meta.get("description"), "description"),
            "category": _txt(extra.get("category"), "category", "other"), "modes": modes,
            "connectors": servidores if pol["allowed"] else [], "blocked_connectors": [] if pol["allowed"] else servidores,
            "mcp_status": pol["status"], "mcp_reason": pol["reason"],
            "cli": [], "skills": skills, "commands": commands, "dir": str(sub), "default_enabled": False,
            "version": _txt(meta.get("version"), "version"),
            "author": _txt(author.get("name") if isinstance(author, dict) else author, "author"),
            "license": _txt(extra.get("license"), "license"),
            "upstream": _txt(extra.get("upstream") or meta.get("homepage"), "upstream"),
            "keywords": _str_list(meta.get("keywords"), "keywords"), "format": "claude", "origin": origin}


def _andromeda_plugin(sub: Path, d: dict) -> dict:
    strict = _bool(d.get("strict"), "strict")
    if strict:                                                 # 1.2: estricto = o cumple entero o no se carga
        from app.skills.plugin_spec import strict_problems
        if (mal := strict_problems(sub, d)):
            raise PluginSpecError("strict: " + "; ".join(mal[:5]))
    skills_dir = sub / "skills"
    skills = sorted(p.name for p in skills_dir.iterdir() if (p / "SKILL.md").exists()) if skills_dir.exists() else []
    pid = _txt(d["id"], "id")
    return {"id": pid, "name": _txt(d.get("name"), "name", pid), "description": _txt(d.get("description"), "description"),
            "category": _txt(d.get("category"), "category"), "modes": _modes(d.get("modes")),
            "connectors": _str_list(d.get("connectors"), "connectors"), "cli": _str_list(d.get("cli"), "cli"),
            "skills": skills, "commands": [], "dir": str(sub), "default_enabled": _bool(d.get("default_enabled"), "default_enabled"),
            "version": _txt(d.get("version"), "version", "1.0.0"), "author": "Andromeda", "license": "", "upstream": "",
            "keywords": [], "format": "andromeda", "origin": "andromeda", "strict": strict,
            "retired": _bool(d.get("retired"), "retired"), "permissions": d.get("permissions") if strict else None,
            "requires_tools": list((d.get("requires") or {}).get("tools") or []) if strict else [],
            "smoke_test": d.get("smoke_test") if strict else []}


_CAT_CACHE: dict[tuple, tuple[tuple, list[dict], list[dict]]] = {}


def _bundled_claude(plugins_dir: Path | None, user_dir: Path | None) -> Path | None:
    if plugins_dir is None:
        return None
    bundled = plugins_dir / "claude"
    if bundled.is_dir() or user_dir is None:
        return bundled
    from app.execution.runtime_pack import directory

    pack = directory(plugins_dir.parent.parent, user_dir.parent)
    return pack / "claude" if pack is not None else bundled


def _catalog_signature(plugins_dir: Path | None, user_dir: Path | None) -> tuple:
    """Huella barata del contenido que `catalog()` lee: mtime/tamaño de cada carpeta de plugin, sus archivos de manifiesto y las
    carpetas de skills/commands (y cada subcarpeta de skill, que es lo que decide si hay SKILL.md). ~450 `stat` frente a parsear
    95 manifiestos YAML/JSON (≈130 ms) en CADA petición de /api/plugins, /directory y /styles."""
    import os
    sig: list = []

    def st(path: str) -> None:
        try:
            x = os.stat(path)
            sig.append((path, x.st_mtime_ns, x.st_size))
        except OSError:
            sig.append((path, None, None))

    def walk(base: Path | None) -> None:
        if base is None:
            return
        st(str(base))
        try:
            subs = sorted(e.path for e in os.scandir(base) if e.is_dir(follow_symlinks=True))
        except OSError:
            return
        for sub in subs:
            if os.path.basename(sub) == "claude" and base == plugins_dir:
                continue                                          # se recorre aparte (es otro nivel)
            st(sub)
            for m in ("plugin.yaml", ".claude-plugin/plugin.json", ".claude-plugin/andromeda.json", ".mcp.json", "andromeda-plugin.json"):
                st(os.path.join(sub, m))
            for d in ("skills", "commands"):
                dd = os.path.join(sub, d)
                st(dd)
                try:
                    for e in os.scandir(dd):
                        if e.is_dir():
                            st(e.path)                            # una skill añadida/quitada cambia la carpeta de la skill
                            st(os.path.join(e.path, "SKILL.md"))      # existencia del manifiesto (mtime de carpeta puede ser grueso)
                except OSError:
                    pass

    walk(plugins_dir)
    if plugins_dir:
        walk(_bundled_claude(plugins_dir, user_dir))
        st(str(Path(plugins_dir) / MCP_LOCK))
    walk(Path(user_dir) if user_dir else None)
    if user_dir:
        st(str(Path(user_dir).parent / "trusted_publishers.json"))   # confiar o revocar a un editor cambia qué .mcp.json se admiten
    return tuple(sig)


SIG_TTL_S = 2.0
_SIG_VISTA: dict = {}                    # (plugins_dir, user_dir) → instante (monotonic) de la última comprobación de la huella


def invalidar_huella() -> None:
    """Fuerza que la próxima lectura del catálogo vuelva a comprobar el disco (tras instalar, quitar o editar un plugin)."""
    _SIG_VISTA.clear()


def catalog(plugins_dir: Path, user_dir: Path | None = None) -> list[dict]:
    """PERF-ARCH: con memoria por huella del disco (ver `_catalog_signature`). Devuelve copias: el llamador puede modificarlas.
    Cualquier cambio en disco (plugin nuevo, manifiesto editado, skill añadida) invalida la entrada en la petición siguiente."""
    import copy
    import time
    key = (str(plugins_dir), str(user_dir))
    hit = _CAT_CACHE.get(key)
    visto = _SIG_VISTA.get(key)
    if hit is not None and visto is not None and time.monotonic() - visto < SIG_TTL_S:
        # 5-dic: la huella recorre miles de archivos (≈130 ms con el catálogo completo) y la UI pide varias rutas seguidas; dentro de
        # SIG_TTL_S se reutiliza la última comprobación. Las rutas que cambian plugins llaman a `invalidar_huella()`.
        with _lock:
            _ERRORS[:] = [dict(e) for e in hit[2]]
        return copy.deepcopy(hit[1])
    try:
        sig = _catalog_signature(plugins_dir, user_dir)
    except Exception:                                              # noqa: BLE001 — sin huella fiable, se calcula siempre
        return _catalog_uncached(plugins_dir, user_dir)
    _SIG_VISTA[key] = time.monotonic()
    if hit is not None and hit[0] == sig:
        with _lock:
            _ERRORS[:] = [dict(e) for e in hit[2]]
        return copy.deepcopy(hit[1])
    out = _catalog_uncached(plugins_dir, user_dir)
    with _lock:
        errs = [dict(e) for e in _ERRORS]
    _CAT_CACHE[key] = (sig, copy.deepcopy(out), errs)
    return out


def _catalog_uncached(plugins_dir: Path, user_dir: Path | None = None) -> list[dict]:
    """Orden = prioridad de ids de skill: Andromeda (plugin.yaml, en castellano) → Claude incluidos → instalados por el usuario.
    N4-011: cada candidato se valida y construye aislado; uno mal tipado se rechaza (queda en `catalog_errors()`) y el resto sigue."""
    out: list[dict] = []
    seen: set[str] = set()
    errores: list[dict] = []

    def _rechazar(sub: Path, exc: Exception) -> None:
        errores.append({"dir": str(sub), "error": f"{type(exc).__name__}: {str(exc)[:160]}"})

    def _listar(base: Path) -> list[Path]:
        try:
            return sorted(base.iterdir())
        except OSError as exc:
            _rechazar(base, exc)
            return []

    if plugins_dir and plugins_dir.exists():
        for sub in _listar(plugins_dir):
            f = sub / "plugin.yaml"
            try:
                if not (sub.is_dir() and f.exists()):
                    continue
                d = _fast_safe_load(f.read_text(encoding="utf-8")) or {}
                if not isinstance(d, dict) or not d.get("id"):
                    continue
                p = _andromeda_plugin(sub, d)
            except Exception as exc:                               # noqa: BLE001 — un plugin roto no tumba el resto
                _rechazar(sub, exc)
                continue
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            out.append(p)
    for base, origin in ((_bundled_claude(plugins_dir, user_dir), "incluido"), (Path(user_dir) if user_dir else None, "instalado")):
        if base is None or not base.exists():
            continue
        for sub in _listar(base):
            try:
                p = _claude_plugin(sub, origin, plugins_dir, Path(user_dir).parent if user_dir else None) if sub.is_dir() else None
            except Exception as exc:                               # noqa: BLE001
                _rechazar(sub, exc)
                continue
            if p and p["id"] not in seen:
                seen.add(p["id"])
                out.append(p)
    with _lock:
        _ERRORS[:] = errores
    return [p for p in out if p.get("origin") == "instalado" or any(
        p.get(field) for field in ("skills","commands","connectors","blocked_connectors","cli"))
        or not (Path(p["dir"])/"skills").is_dir()]


def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / "plugins_state.json"


def load_state(data_dir: Path) -> dict:
    try:
        d = json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                          # noqa: BLE001
        return {}


def save_state(data_dir: Path, state: dict) -> None:
    with _lock:
        p = _state_path(data_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(p, json.dumps(state, ensure_ascii=False, indent=1))


def is_enabled(plugin: dict, state: dict) -> bool:
    """Lo que eligió el usuario; si nunca tocó el plugin, `default_enabled` del catálogo."""
    s = state.get(plugin["id"])
    if isinstance(s, dict) and "enabled" in s:
        return s["enabled"] is True                            # N4-011: «false» (texto) o 1 no activan nada
    return plugin.get("default_enabled") is True


def offered(plugins: list[dict], state: dict) -> list[dict]:
    """Los que se enseñan y se proponen: fuera los retirados, salvo que el usuario ya los tenga activos (nadie pierde lo que usa)."""
    return [p for p in plugins if not p.get("retired") or is_enabled(p, state)]


def user_plugins_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "plugins"


def enabled_skill_dirs(plugins_dir: Path, data_dir: Path, project_root=None) -> list[tuple]:
    """(carpeta de skills o de comandos, id, modos activos) de cada plugin activo. Los comandos de Claude (commands/*.md)
    se cargan como skills que solo se activan con /nombre."""
    st = load_state(data_dir)
    out = []
    off = {}
    if project_root:                                    # AD4 IN: instalaciones desactivadas SOLO para este proyecto (disabled_projects)
        from app.data.install_manifest import disabled_for
        off = disabled_for(project_root).get("ids", {}).get("plugin", set())
    for p in catalog(plugins_dir, user_plugins_dir(data_dir)):
        if not is_enabled(p, st) or p["id"] in off:
            continue
        sp = st.get(p["id"])
        sm = sp.get("modes") if isinstance(sp, dict) else None
        elegidos = tuple(m for m in sm if m in MODES) if isinstance(sm, list) and all(isinstance(m, str) for m in sm) else ()
        modos = elegidos or tuple(p["modes"])                  # estado ilegible → los modos del propio plugin, nunca «todos»
        for sub in ("skills", "commands"):
            if (Path(p["dir"]) / sub).exists():
                out.append((Path(p["dir"]) / sub, p["id"], modos))
    # P8/P66: paquetes Andromeda instalados, AUTORIZADOS y activos globalmente (los de proyecto se resuelven por proyecto)
    try:
        from app.packages import PackageStore, digest as _digest
        ps = PackageStore(data_dir)
        activos = ps.active_for(None)
    except Exception:                                   # noqa: BLE001 — un almacén roto no impide arrancar
        return out
    for n in activos:
        try:                                            # N4-001: un paquete roto no impide cargar los demás
            d = ps.get(n) or {}
            aut = d.get("authorized")
            if not (isinstance(aut, dict) and aut.get("digest") == d.get("digest")):
                continue
            vdir = ps.root / n / d["version"]
            if _digest(vdir) != aut["digest"]:          # el contenido REAL en disco debe ser el autorizado, no solo los metadatos
                continue
            sk = vdir / "skills"
            if sk.exists():
                out.append((sk, n, MODES))
        except Exception:                               # noqa: BLE001
            continue
    return out
