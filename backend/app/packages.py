"""packages.py — paquetes Andromeda y catálogo (P8 + P66).

Paquete = carpeta con `andromeda-plugin.json` y opcionalmente skills/, commands/, agents/, mcp.yaml. También se leen
plugins de Claude (`.claude-plugin/plugin.json`) con soporte PARCIAL explícito: se dice qué componente no funciona y por qué.

Ciclo de vida (operaciones DISTINTAS; nada se autoactiva):
  install   copia el paquete verificado (sha256 del árbol) a <datos>/packages/<nombre>/<versión>/ — no ejecuta nada
  authorize el usuario acepta las capacidades pedidas (sandbox, red, herramientas) de ESA versión y digest
  activate  lo activa globalmente o para un proyecto (ámbito por proyecto)
  update    instala la nueva versión; si cambian las capacidades o el digest, queda «pendiente de revisión» con el diff
            y la versión anterior sigue activa; `rollback` vuelve a la anterior
Namespaces: los componentes se exponen como «paquete:componente»; si dos paquetes activos exponen el mismo nombre corto,
se informa la colisión y ninguno gana en silencio.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from app.skills import integrity as _integrity

MANIFEST = _integrity.MANIFEST_FILE
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
SANDBOX = ("none", "workspace", "strict")
NETWORK = ("off", "ask", "allowlist")
HOOK_TYPES = ("command",)             # tipos permitidos en paquetes (detrás de andromeda_plugin_hooks)
HOOK_EVENTS = ("pre_tool", "post_tool", "post_turn")
MAX_FILES, MAX_BYTES = 500, 20 * 1024 * 1024
RISK = ("normal", "high")
_lock = threading.RLock()

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "andromeda-plugin.json", "type": "object",
    "required": ["name", "version", "description"],
    "properties": {
        "name": {"type": "string", "pattern": NAME_RE.pattern}, "version": {"type": "string", "pattern": SEMVER.pattern},
        "description": {"type": "string", "maxLength": 1024}, "author": {"type": "string"}, "license": {"type": "string"},
        "requires": {"type": "object", "properties": {"andromeda_min": {"type": "string"}, "ollama_min": {"type": "string"}}},
        "permissions": {"type": "object", "properties": {"sandbox": {"enum": list(SANDBOX)}, "network": {"enum": list(NETWORK)},
                                                         "domains": {"type": "array", "items": {"type": "string"}},
                                                         "tools": {"type": "array", "items": {"type": "string"}}}},
        "components": {"type": "object", "properties": {k: {"type": "array", "items": {"type": "string"}}
                                                        for k in ("skills", "commands", "agents")} |
                       {"mcp": {"type": "string"}, "hooks": {"type": "array", "items": {"type": "object"}}}},
        "userConfig": {"type": "object"}}}
CATALOG_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "title": "marketplace.json", "type": "object",
    "required": ["packages"], "properties": {"packages": {"type": "array", "items": {
        "type": "object", "required": ["name", "source", "sha256", "risk", "summary"],
        "properties": {"name": {"type": "string"}, "version": {"type": "string"},
                       "source": {"type": "object", "required": ["type"], "properties": {"type": {"enum": ["git", "path", "url"]},
                                                                                        "ref": {"type": "string"}}},
                       "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, "risk": {"enum": list(RISK)},
                       "summary": {"type": "string", "maxLength": 300}}}}}}


class PackageError(Exception):
    pass


# ── digest y validación ────────────────────────────────────────────────────────────────────────────
def _files(folder: Path) -> list[Path]:
    out = []
    for p in sorted(folder.rglob("*")):
        if p.is_symlink():
            raise PackageError(f"enlace simbólico no permitido: {p.relative_to(folder)}")
        if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store":
            out.append(p)
    return out


def digest(folder: Path | str) -> str:
    """sha256 del árbol: rutas relativas (POSIX) + contenido, en orden. Mismo resultado en cualquier SO."""
    folder = Path(folder)
    h = hashlib.sha256()
    for p in _files(folder):
        h.update(p.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def capabilities(manifest: dict) -> dict:
    p = manifest.get("permissions") or {}
    comp = manifest.get("components") or {}
    return {"sandbox": p.get("sandbox", "workspace"), "network": p.get("network", "off"), "domains": sorted(p.get("domains") or []),
            "tools": sorted(p.get("tools") or []), "hooks": sorted(f"{h.get('event')}:{h.get('type')}" for h in comp.get("hooks") or []),
            "mcp": bool(comp.get("mcp"))}


def capability_diff(old: dict, new: dict) -> dict:
    """Qué AMPLÍA la nueva versión (lo que exige revisión)."""
    orden_s, orden_n = {k: i for i, k in enumerate(("strict", "workspace", "none"))}, {k: i for i, k in enumerate(NETWORK)}
    mas = {}
    if orden_s.get(new["sandbox"], 0) > orden_s.get(old["sandbox"], 0):
        mas["sandbox"] = [old["sandbox"], new["sandbox"]]
    if orden_n.get(new["network"], 0) > orden_n.get(old["network"], 0):
        mas["network"] = [old["network"], new["network"]]
    for k in ("domains", "tools", "hooks"):
        nuevos = sorted(set(new[k]) - set(old[k]))
        if nuevos:
            mas[k] = nuevos
    if new["mcp"] and not old["mcp"]:
        mas["mcp"] = True
    return mas


_COMP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _inside(folder: Path, rel: str) -> Path | None:
    """N4-004: ruta relativa que, resuelta, queda DENTRO del paquete (sin absolutas, `..` ni enlaces que escapen)."""
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        return None
    base = folder.resolve()
    try:
        p = (base / rel).resolve()
        p.relative_to(base)
    except (ValueError, OSError):
        return None
    return p


def validate_package(folder: Path | str) -> dict:
    folder = Path(folder)
    errors, warnings, unsupported = [], [], []
    res = {"ok": False, "errors": errors, "warnings": warnings, "unsupported": unsupported, "manifest": {}, "connectors": {},
           "format": None}
    if not folder.is_dir():
        errors.append("la carpeta no existe")
        return res
    try:
        files = _files(folder)
    except PackageError as exc:
        errors.append(str(exc))
        return res
    if len(files) > MAX_FILES or sum(p.stat().st_size for p in files) > MAX_BYTES:
        errors.append(f"el paquete supera {MAX_FILES} archivos o {MAX_BYTES // (1024 * 1024)} MB")
    m = _read_json(folder / MANIFEST)
    if m:
        res["format"] = "andromeda"
    else:
        cm = _read_json(folder / ".claude-plugin" / "plugin.json")
        if not cm:
            errors.append(f"falta {MANIFEST} (o .claude-plugin/plugin.json)")
            return res
        res["format"] = "claude"
        m = {"name": cm.get("name", ""), "version": cm.get("version") or "0.0.0", "description": cm.get("description") or "",
             "components": {"skills": sorted(p.name for p in (folder / "skills").glob("*") if (p / "SKILL.md").exists())}}
        if (folder / "hooks").exists() or "hooks" in cm:
            unsupported.append("hooks de Claude: no se ejecutan (Andromeda solo admite hooks propios y apagados por defecto)")
        if (folder / "agents").exists():
            unsupported.append("agents/ de Claude: no se cargan (los subagentes de Andromeda se declaran aparte)")
        if cm.get("lspServers") or (folder / ".lsp.json").exists():
            unsupported.append("servidores LSP: no compatibles")
    res["manifest"] = m
    name, ver = str(m.get("name") or ""), str(m.get("version") or "")
    if not NAME_RE.match(name):
        errors.append(f"name «{name}» no válido: minúsculas, números y guiones (≤ 64)")
    if not SEMVER.match(ver):
        errors.append(f"version «{ver}» no es semver (x.y.z)")
    if not str(m.get("description") or "").strip():
        errors.append("description obligatoria")
    perms = m.get("permissions") or {}
    if perms.get("sandbox", "workspace") not in SANDBOX:
        errors.append(f"permissions.sandbox debe ser uno de {SANDBOX}")
    if perms.get("network", "off") not in NETWORK:
        errors.append(f"permissions.network debe ser uno de {NETWORK}")
    if perms.get("sandbox") == "none":
        warnings.append("pide ejecutar SIN sandbox: riesgo alto, revisión obligatoria")
    if perms.get("network") == "allowlist" and not perms.get("domains"):
        errors.append("network=allowlist sin dominios")
    if "*" in (perms.get("tools") or []) or "*" in (perms.get("domains") or []):
        errors.append("permisos excesivos: «*» no se admite en tools ni domains")
    comp = m.get("components") or {}
    for h in comp.get("hooks") or []:
        if not isinstance(h, dict) or h.get("type") not in HOOK_TYPES or h.get("event") not in HOOK_EVENTS:
            errors.append(f"hook no permitido: {h} (tipos {HOOK_TYPES}, eventos {HOOK_EVENTS})")
    from app.skills.lint import lint_folder
    for kind in ("skills", "commands", "agents"):
        for c in comp.get(kind) or []:
            if not isinstance(c, str) or not _COMP_NAME_RE.match(c) or ".." in c:
                errors.append(f"componente {kind} «{c}» no válido: solo nombre simple, sin rutas (fuera del paquete no se lee)")
    if comp.get("mcp") and _inside(folder, comp["mcp"]) is None:
        errors.append(f"mcp «{comp['mcp']}» apunta fuera del paquete")
    for sk in comp.get("skills") or []:
        if not isinstance(sk, str) or not _COMP_NAME_RE.match(sk) or ".." in sk:
            continue
        d = folder / "skills" / sk
        if not (d / "SKILL.md").exists():
            errors.append(f"skill «{sk}» declarada pero sin skills/{sk}/SKILL.md")
            continue
        for f in lint_folder(d, strict=True):
            (errors if f.level == "error" else warnings).append(f"skill {sk}: {f.rule}: {f.message}")
    if comp.get("mcp") and _inside(folder, comp["mcp"]) is not None:
        try:
            import yaml
            d = yaml.safe_load(_inside(folder, comp["mcp"]).read_text(encoding="utf-8")) or {}
            res["connectors"] = {k: v for k, v in (d.get("servers") or d).items() if isinstance(v, dict)}
        except Exception as exc:                          # noqa: BLE001
            errors.append(f"mcp: no se pudo leer {comp['mcp']}: {str(exc)[:100]}")
        from app.mcp.imported import pin_status
        for nombre, srv in res["connectors"].items():
            st, motivo = pin_status([srv.get("command", "")] + list(srv.get("args") or []))
            if st == "unpinned":
                errors.append(f"conector {nombre}: {motivo}")
    res["ok"] = not errors
    return res


def validate_catalog(d: dict) -> list[str]:
    errs = []
    if not isinstance(d, dict) or not isinstance(d.get("packages"), list):
        return ["marketplace.json: se esperaba {packages: [...]}"]
    for i, p in enumerate(d["packages"]):
        if not isinstance(p, dict):
            errs.append(f"#{i}: entrada no válida")
            continue
        for k in ("name", "source", "sha256", "risk", "summary"):
            if k not in p:
                errs.append(f"#{i} {p.get('name', '?')}: falta {k}")
        if not re.match(r"^[0-9a-f]{64}$", str(p.get("sha256", ""))):
            errs.append(f"#{i} {p.get('name', '?')}: sha256 no válido")
        if (p.get("source") or {}).get("type") not in ("git", "path", "url"):
            errs.append(f"#{i} {p.get('name', '?')}: source.type debe ser git|path|url")
        if p.get("risk") not in RISK:
            errs.append(f"#{i} {p.get('name', '?')}: risk debe ser normal|high")
    return errs


# ── almacén de paquetes instalados ─────────────────────────────────────────────────────────────────
class PackageStore:
    def __init__(self, data_dir: Path | str):
        self.root = Path(data_dir) / "packages"
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "state.json"

    def _state(self) -> dict:
        return _read_json(self.state_path) or {"packages": {}}

    def _save(self, st: dict) -> None:
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.state_path, json.dumps(st, ensure_ascii=False, indent=1))

    def get(self, name: str) -> dict | None:
        return self._state()["packages"].get(name)

    def install(self, folder: Path | str, *, expected_sha256: str | None = None) -> dict:
        """Verifica y copia. NO ejecuta código del paquete ni lo activa. Una versión nueva de uno ya instalado es `update`."""
        src = Path(folder)
        with _lock:
            stage = self.root / f".stage-{os.getpid()}-{threading.get_ident()}-{time.monotonic_ns()}"
            try:
                try:
                    _files(src)                                      # rechaza enlaces simbólicos antes de copiar
                    shutil.copytree(src, stage, symlinks=False)      # N4-005: UNA instantánea; todo lo demás sale de ella
                except (OSError, shutil.Error) as exc:
                    raise PackageError(f"no se pudo leer el paquete: {str(exc)[:120]}") from exc
                return self._install_staged(stage, expected_sha256)
            finally:
                shutil.rmtree(stage, ignore_errors=True)

    def _install_staged(self, folder: Path, expected_sha256: str | None) -> dict:
        v = validate_package(folder)
        if not v["ok"]:
            raise PackageError("paquete inválido: " + "; ".join(v["errors"][:5]))
        dg = digest(folder)
        if expected_sha256 and dg != expected_sha256:
            raise PackageError(f"sha256 no coincide (esperado {expected_sha256[:12]}…, calculado {dg[:12]}…)")
        integ = self.verify_integrity(folder)                       # NEW-60: firma/integridad; NUNCA concede permisos
        if integ["status"] in _integrity.BLOCK:
            raise PackageError(f"paquete rechazado ({integ['status']}): " + "; ".join(integ["problems"][:3]))
        name, ver = v["manifest"]["name"], v["manifest"]["version"]
        st = self._state()
        cur = st["packages"].get(name)
        author = str(v["manifest"].get("author") or "")
        if cur is not None and author != cur.get("author", ""):     # P77: el nombre comercial no identifica al dueño
            raise PackageError(f"«{name}» ya está instalado de otro propietario ({cur.get('author') or 'sin autor'}): "
                               "no se acepta como actualización; desinstala el anterior si de verdad quieres cambiarlo")
        dest = self.root / name / ver
        conocidos = {}                                              # N4-001: versiones que el estado ya referencia
        if cur is not None:
            conocidos[cur["version"]] = cur["digest"]
            for extra in (cur.get("previous"), cur.get("pending")):
                if extra:
                    conocidos[extra["version"]] = extra["digest"]
        if cur is not None and ver in conocidos:
            if conocidos[ver] != dg:
                raise PackageError(f"la misma versión {ver} de «{name}» ya está instalada con otro contenido: sube la versión; "
                                   "no se sobrescribe una versión en uso")
            if ver == cur["version"]:
                return {"status": "unchanged", "name": name, "version": ver}
        if dest.exists():
            if cur is None and digest(dest) == dg:
                pass                                               # resto idéntico de una instalación interrumpida
            elif cur is None or ver not in conocidos:
                shutil.rmtree(dest)                                # restos sin referencia en el estado
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(folder, dest)                               # la instantánea verificada pasa a ser la instalada
        caps = capabilities(v["manifest"])
        entrada = {"version": ver, "digest": dg, "capabilities": caps, "format": v["format"], "unsupported": v["unsupported"],
                   "author": author, "files": sorted(p.relative_to(dest).as_posix() for p in _files(dest)),
                   "integrity": {k: integ[k] for k in ("status", "publisher", "key_id")}}
        if cur is None:
            st["packages"][name] = {**entrada, "authorized": None, "active": {"global": False, "projects": []},
                                    "pending": None, "previous": None}
            res = {"status": "installed", "name": name, "version": ver, "capabilities": caps, "unsupported": v["unsupported"],
                   "integrity": entrada["integrity"]}
        else:                                          # actualización: separar de activar/autorizar
            diff = capability_diff(cur["capabilities"], caps)
            antes = cur.get("integrity") or {}
            if antes.get("key_id") and (antes.get("key_id"), antes.get("publisher")) != (integ.get("key_id"), integ.get("publisher")):
                diff["publisher"] = [antes.get("publisher") or antes["key_id"], integ.get("publisher") or integ.get("key_id") or "sin firma"]
            if diff or (cur.get("authorized") and cur["authorized"].get("digest") != dg):
                cur["pending"] = {**entrada, "diff": diff}
                res = {"status": "pending_review", "name": name, "version": ver, "diff": diff,
                       "message": "la nueva versión cambia permisos o contenido: revísala; la anterior sigue activa"}
            else:
                cur["previous"] = self._snapshot(cur)
                cur.update(entrada)
                res = {"status": "updated", "name": name, "version": ver}
        self._save(st)
        return res

    def verify_integrity(self, folder: Path) -> dict:
        """NEW-60: bloque `integrity`/`signature` de `andromeda-plugin.json` contra los archivos y el almacén de claves de confianza."""
        m, err = _integrity.read_manifest_from_folder(folder)
        if err:
            return {"status": "invalid", "problems": [err], "publisher": None, "key_id": None}
        return _integrity.verify(m, _integrity.folder_hashes(folder), _integrity.TrustStore(self.root.parent))

    @staticmethod
    def _snapshot(cur: dict) -> dict:
        """Lo necesario para volver a esta versión, INCLUIDA la autorización que realmente tuvo (N4-002)."""
        s = {k: cur[k] for k in ("version", "digest", "capabilities", "files", "format", "unsupported", "author") if k in cur}
        s["authorized"] = cur.get("authorized")
        return s

    def review(self, name: str, accept: bool) -> dict:
        with _lock:
            st = self._state()
            cur = st["packages"].get(name)
            if not cur or not cur.get("pending"):
                raise PackageError("no hay ninguna versión pendiente de revisión")
            p = cur.pop("pending")
            cur["pending"] = None
            if accept:
                cur["previous"] = self._snapshot(cur)
                cur.update({k: p[k] for k in ("version", "digest", "capabilities", "format", "unsupported", "author", "files") if k in p})
                cur["authorized"] = None                    # permisos nuevos: hay que volver a autorizarlos
            self._save(st)
            return {"name": name, "version": cur["version"], "accepted": accept, "needs_authorization": accept}

    def authorize(self, name: str, *, digest_seen: str) -> dict:
        with _lock:
            st = self._state()
            cur = st["packages"].get(name)
            if not cur:
                raise PackageError("no instalado")
            if digest_seen != cur["digest"]:
                raise PackageError("el digest no coincide con lo que se revisó")
            cur["authorized"] = {"digest": cur["digest"], "capabilities": cur["capabilities"]}
            self._save(st)
        return {"name": name, "authorized": True}

    def activate(self, name: str, *, project_id: str | None = None, on: bool = True) -> dict:
        with _lock:
            st = self._state()
            cur = st["packages"].get(name)
            if not cur:
                raise PackageError("no instalado")
            if on and (not cur.get("authorized") or cur["authorized"].get("digest") != cur["digest"]):
                raise PackageError("autoriza antes sus permisos (authorize)")
            act = cur["active"]
            if project_id:
                act["projects"] = sorted(set(act["projects"]) | {project_id}) if on else [p for p in act["projects"] if p != project_id]
            else:
                act["global"] = bool(on)
            self._save(st)
        return {"name": name, "active": cur["active"]}

    def rollback(self, name: str) -> dict:
        with _lock:
            st = self._state()
            cur = st["packages"].get(name)
            if not cur or not cur.get("previous"):
                raise PackageError("no hay versión anterior")
            prev = cur["previous"]
            vdir = self.root / name / prev["version"]
            try:
                actual = digest(vdir) if vdir.is_dir() else None
            except PackageError:
                actual = None
            if actual != prev["digest"]:
                raise PackageError("la versión anterior no supera la comprobación de integridad (digest alterado o ausente): "
                                   "no se restaura")
            cur["previous"] = self._snapshot(cur)
            cur.update({k: v for k, v in prev.items() if k != "authorized"})
            # N4-002: se restaura la autorización que esa versión REALMENTE tuvo (puede ser ninguna); nunca se fabrica una
            auth = prev.get("authorized")
            cur["authorized"] = auth if auth and auth.get("digest") == cur["digest"] else None
            if cur["authorized"] is None:
                cur["active"] = {"global": False, "projects": []}
            self._save(st)
        return {"name": name, "version": cur["version"], "needs_authorization": cur["authorized"] is None}

    def uninstall(self, name: str) -> dict:
        """P77: desinstalación conservadora: borra SOLO los archivos que vinieron en el paquete (lista del manifiesto de
        instalación); lo que el usuario añadió dentro se conserva y se informa."""
        with _lock:
            st = self._state()
            cur = st["packages"].pop(name, None)
            if not cur:
                raise PackageError("no instalado")
            self._save(st)
        kept, removed = [], 0
        base = self.root / name
        conocidos = {cur["version"]: set(cur.get("files") or [])}
        for extra in (cur.get("previous"), cur.get("pending")):
            if extra and extra.get("files") is not None:
                conocidos[extra["version"]] = set(extra["files"])
        for vdir in base.iterdir() if base.exists() else []:
            propios = conocidos.get(vdir.name)             # versión sin lista conocida → no se toca nada suyo (N4-003)
            if propios is None:
                kept.extend(str(x) for x in sorted(vdir.rglob("*")) if x.is_file())
                continue
            for p in sorted((x for x in vdir.rglob("*") if x.is_file()), reverse=True):
                rel = p.relative_to(vdir).as_posix()
                if rel in propios:
                    p.unlink()
                    removed += 1
                else:
                    kept.append(str(p))
            for d in sorted((x for x in vdir.rglob("*") if x.is_dir()), key=lambda x: -len(str(x))):
                if not any(d.iterdir()):
                    d.rmdir()
            if not any(vdir.iterdir()):
                vdir.rmdir()
        if base.exists() and not any(base.iterdir()):
            base.rmdir()
        return {"name": name, "removed": removed, "kept": kept}

    def active_for(self, project_id: str | None = None) -> list[str]:
        return sorted(n for n, p in self._state()["packages"].items()
                      if p["active"]["global"] or (project_id and project_id in p["active"]["projects"]))

    def components(self, project_id: str | None = None) -> dict:
        """«paquete:componente» de los activos y colisiones de nombre corto (ninguno gana en silencio)."""
        vistos: dict[str, list[str]] = {}
        out = []
        for n in self.active_for(project_id):
            p = self._state()["packages"][n]
            m = _read_json(self.root / n / p["version"] / MANIFEST)
            for kind in ("skills", "commands", "agents"):
                for c in (m.get("components") or {}).get(kind) or []:
                    out.append(f"{n}:{c}")
                    vistos.setdefault(c, []).append(n)
        return {"components": out, "collisions": {c: ps for c, ps in vistos.items() if len(ps) > 1}}
