"""core/install_tx.py — IN-01/IN-02: UNA transacción para todo lo que Andromeda instala o importa (mcp, hook, skill, plugin, convention, model).

    plan() → [aprobación por huella: approve()] → apply() → manifiesto → verify() → informe;  rollback() deshace byte a byte.

Garantías:
· plan() no toca ningún ámbito: solo guarda el registro del plan en <estado>/plans/. Trae diff por archivo, comandos y líneas MCP LITERALES,
  hooks, permisos y `allowed-tools` (con su clase), tokens, origen/versión/huella, ámbito y dependencias, en JSON y en texto legible.
· approve() exige `by="human:<quien>"` y la huella EXACTA del plan; las herramientas peligrosas exigen una aprobación aparte (lista exacta).
  Nada la da un modelo: no es una herramienta del agente y la ruta HTTP rechaza las llamadas internas. Un paquete en cuarentena no se aprueba.
· apply() comprueba que el disco sigue como se planeó, guarda lo previo en `version_store`, escribe, anota el manifiesto, verifica que lo
  aplicado == lo aprobado (huella de archivos) y, ante CUALQUIER fallo, restaura el estado previo (también las carpetas creadas).
· Versiones fijadas; una fuente de terceros nunca se actualiza sola (`trigger` de actualización automática ⇒ rechazo).
"""
from __future__ import annotations

import base64
import binascii
import difflib
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from pathlib import Path

from app.installation import quarantine as iq
from app.installation import scan as iscan
from app.data import install_manifest as im
from app.platform_support.fsutil import atomic_write_json, locked
from app.data.install_manifest import InstallError, doctor, get_state_dir  # noqa: F401  (API pública del contrato)
from app.data import install_manifest as _imf
from app.data.version_store import VersionError

def _invalida_catalogo() -> None:
    """Instalar, quitar o revertir cambia el disco que mira el catálogo de plugins: se fuerza su relectura (si no, tardaba hasta 2 s en verse)."""
    try:
        from app import plugins as _pl
        _pl.invalidar_huella()
    except Exception:                                            # noqa: BLE001 — la caché del catálogo nunca debe romper una instalación
        pass


def _y_invalida(fn):
    import functools

    @functools.wraps(fn)
    def w(*a, **k):
        try:
            return fn(*a, **k)
        finally:                                                 # también si falla o se deshace: el disco pudo cambiar a medias
            _invalida_catalogo()
    return w


def uninstall(install_id, *, dry_run: bool = True, **kw):
    """Plan o ejecución de desinstalación (ver install_manifest.uninstall). Ejecutarla invalida el catálogo de plugins."""
    r = _imf.uninstall(install_id, dry_run=dry_run, **kw)
    if not dry_run:
        _invalida_catalogo()
    return r


def prune(*a, **kw):
    """Poda de instalaciones (ver install_manifest.prune). Si borra algo, invalida el catálogo de plugins."""
    r = _imf.prune(*a, **kw)
    if not kw.get("dry_run", True):
        _invalida_catalogo()
    return r


KINDS = ("mcp", "hook", "skill", "plugin", "convention", "model")
TRUST = ("integrada", "verificada", "comunidad", "local")
SCOPES = ("user", "project", "local")
MAX_COMPONENTS, MAX_FILES, MAX_FILE, MAX_TOTAL, PLAN_TTL = 50, 300, 5 * 1024 * 1024, 20 * 1024 * 1024, 24 * 3600
NONCE_TTL = 15 * 60                                              # S-02: el código de aprobación de un solo uso caduca antes que el plan
_CID = re.compile(r"^[A-Za-z0-9][\w.:@/+-]{0,127}$")
_PID = re.compile(r"^p-[0-9a-f]{12}$")
_BY = re.compile(r"^human:\S[^\n]{0,63}$")
_FLOAT = re.compile(r"^(|latest|\*|main|master|head|dev|nightly)$|[\^~<>*]", re.I)
_AUTO = ("auto-update", "background", "scheduled", "auto")


def _canon(o) -> str:
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _h(o) -> str:
    return hashlib.sha256(_canon(o).encode()).hexdigest()


# ── ámbito y registro de planes ──────────────────────────────────────────────
def _scope_root(scope: str, env: dict) -> tuple[Path, str | None]:
    if scope not in SCOPES:
        raise InstallError(f"ámbito no válido: {scope!r} (user, project, local)")
    pr = env.get("project_root")
    if scope != "user":
        if not pr or not Path(pr).is_absolute() or not Path(pr).is_dir():
            raise InstallError("este ámbito necesita `project_root` (carpeta absoluta existente)")
        pr = str(Path(pr).resolve())
    if env.get("scope_root"):
        r = Path(env["scope_root"]).resolve()
    elif scope == "user":
        from app.platform_support import paths
        r = paths.data_dir().resolve()
    elif scope == "project":
        r = Path(pr)
    else:
        r = Path(pr) / ".andromeda" / "local"
    return r, pr


def _plan_path(sd: Path, pid: str) -> Path:
    if not _PID.match(str(pid)):
        raise InstallError("id de plan no válido")
    return Path(sd) / "plans" / f"{pid}.json"


def _load(sd: Path, pid: str) -> dict:
    try:
        return json.loads(_plan_path(sd, pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InstallError("plan no encontrado") from None


def _save(sd: Path, rec: dict) -> None:
    atomic_write_json(_plan_path(sd, rec["id"]), rec, indent=1, default=str)


# ── plan ─────────────────────────────────────────────────────────────────────
def _check_target(root: Path, rel: str, sd: Path) -> Path:
    try:
        name = iq.safe_member_name(rel)
    except iq.ExtractError as e:
        raise InstallError(str(e)) from None
    cur = root
    for part in name.split("/")[:-1]:
        cur = cur / part
        if cur.is_symlink():
            raise InstallError(f"enlace simbólico en el camino de destino: {name}")
    t = root / name
    if t.is_symlink() or t.is_dir():
        raise InstallError(f"el destino es un enlace o una carpeta: {name}")
    rt, sdr = t.resolve(), Path(sd).resolve()
    if root.resolve() not in rt.parents or sdr in rt.parents:
        raise InstallError(f"el destino sale del ámbito: {name}")
    return t


def _blob(f: dict) -> bytes:
    if f.get("content_b64") is not None:
        try:
            return base64.b64decode(f["content_b64"], validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise InstallError(f"content_b64 no válido: {f.get('path')}") from None
    sp = f.get("src_path")
    if sp:
        p = Path(sp)
        if not p.is_absolute() or p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE:
            raise InstallError(f"src_path no válido, enlace o demasiado grande: {f.get('path')}")
        return p.read_bytes()
    raise InstallError(f"el archivo no trae contenido: {f.get('path')}")


def _trust(c: dict, env: dict, content_sha: str) -> tuple[str, str]:
    d = c.get("trust") if c.get("trust") in TRUST else "local"
    src = str(c.get("source") or "")
    remote = bool(re.match(r"^(https?://|git\+|git@|registry:|npm:|pypi:|hub:)", src, re.I))
    fallback = "comunidad" if remote else "local"
    if d == "integrada" and str(c["id"]) not in set(env.get("builtin_ids") or ()):
        return fallback, "se declaraba integrada pero no está en la lista de integradas"
    if d == "verificada":
        v = (env.get("verified") or {}).get(src)
        if not v or not hmac.compare_digest(str(v), content_sha):
            return fallback, "se declaraba verificada pero su huella no figura en la lista de verificadas"
    return d, "declarada y aceptada" if d != fallback or d in ("comunidad", "local") else "declarada"


def _diff(old: bytes | None, new: bytes) -> dict:
    def txt(b):
        return None if b is None or b"\x00" in b[:4096] else b.decode("utf-8", "replace")
    a, b = ("" if old is None else txt(old)), txt(new)
    if a is None or b is None or len(new) > 1024 * 1024:
        return {"binary": True, "diff": "", "truncated": False}
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), "antes", "después", lineterm="", n=2))
    return {"binary": False, "diff": "\n".join(lines[:400]), "truncated": len(lines) > 400}


def plan(components: list[dict], scope: str, env: dict | None = None, *, state_dir=None) -> dict:
    """Plan SIN efectos sobre el ámbito. Lanza InstallError ante entradas inválidas; un paquete peligroso de terceros sale `quarantined`."""
    env = dict(env or {})
    sd = get_state_dir(state_dir)
    if not isinstance(components, list) or not components or len(components) > MAX_COMPONENTS:
        raise InstallError("components debe ser una lista de 1 a 50 componentes")
    root, project = _scope_root(scope, env)
    manifests = im.list_manifests(sd)
    own = im.owners(sd)
    comp_installs = {(c["kind"], c["id"]): m["install_id"] for m in manifests for c in m["components"]}
    installed_ids = {c["id"] for m in manifests for c in m["components"]}
    plan_ids = {str(c.get("id")) for c in components if isinstance(c, dict)}
    seen_paths: set[str] = set()
    norm, blobs, warnings, total = [], {}, [], 0
    for raw in components:
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS or not _CID.match(str(raw.get("id") or "")):
            raise InstallError(f"componente no válido (kind en {KINDS}, id alfanumérico): {str(raw)[:80]}")
        cid = str(raw["id"])
        files, bl = [], {}
        if len(raw.get("files") or []) > MAX_FILES:
            raise InstallError(f"demasiados archivos en {cid}")
        for f in raw.get("files") or []:
            data = _blob(f)
            total += len(data)
            if len(data) > MAX_FILE or total > MAX_TOTAL:
                raise InstallError(f"archivo o paquete demasiado grande: {f.get('path')}")
            s = im.sha(data)
            if f.get("sha256") and not hmac.compare_digest(str(f["sha256"]).lower(), s):
                raise InstallError(f"la huella declarada de {f.get('path')} no coincide con su contenido")
            target = _check_target(root, str(f.get("path")), sd)
            rel = target.relative_to(root).as_posix()
            k = os.path.normcase(rel).casefold()
            if k in seen_paths:
                raise InstallError(f"dos componentes escriben el mismo archivo: {rel}")
            seen_paths.add(k)
            before = im.file_sha(target)
            prev = [o for o in own.get(os.path.normcase(str(target)), []) if comp_installs.get((raw["kind"], cid)) != o[0]]
            if prev and not f.get("shared"):
                raise InstallError(f"{rel} pertenece a otra instalación ({prev[0][0]}); márcalo `shared` si es un archivo compartido")
            old = target.read_bytes() if before else None
            d = _diff(old, data)
            files.append({"path": rel, "sha256": s, "size": len(data), "before_sha256": before, "shared": bool(f.get("shared") or before),
                          "data": bool(f.get("data")), "action": "create" if before is None else "unchanged" if before == s else "modify",
                          "binary": d["binary"], "diff": d["diff"], "diff_truncated": d["truncated"]})
            bl[rel] = data
        content_sha = _h(sorted((x["path"], x["sha256"]) for x in files))
        pin = (env.get("pins") or {}).get(cid)
        if pin and str(pin) != content_sha and str(pin) != str(raw.get("sha256")):
            raise InstallError(f"{cid}: la huella fijada no coincide con el contenido")
        trust, why = _trust(raw, env, content_sha)
        version = str(raw.get("version") or "")
        if _FLOAT.search(version) and trust != "integrada":
            raise InstallError(f"{cid}: versión flotante ({version!r}); fija una versión o una huella")
        key = (raw["kind"], cid)
        upd = None
        if key in comp_installs:
            prevc = next(c for m in manifests for c in m["components"] if (c["kind"], c["id"]) == key)
            if prevc.get("version") != version or prevc.get("content_sha256") != content_sha:
                upd = {"from_version": prevc.get("version"), "from_install": comp_installs[key]}
                if env.get("trigger") in _AUTO and trust != "integrada":
                    raise InstallError(f"{cid}: una fuente de terceros no se actualiza sola; hace falta una acción de la persona")
        elif env.get("trigger") in _AUTO and trust != "integrada":
            raise InstallError(f"{cid}: una fuente de terceros no se instala sola")
        deps = [str(x) for x in raw.get("depends") or []]
        for dep in deps:
            if dep not in plan_ids and dep not in installed_ids:
                raise InstallError(f"{cid}: falta la dependencia {dep}")
        mcp = [{"name": str(m.get("name")), "command": str(m.get("command") or ""), "args": [str(a) for a in m.get("args") or []]}
               for m in raw.get("mcp") or [] if isinstance(m, dict)]
        for m in mcp:
            m["line"] = iscan.command_line(m)
        tools = [t for t in [*(raw.get("allowed_tools") or []), *(raw.get("permissions") or [])] if isinstance(t, str)]
        tk = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else None
        if tk is None:
            tk = {"always": None, "on_demand": -(-sum(len(b) for b in bl.values()) // 4), "estimated": True}
        c = {"kind": raw["kind"], "id": cid, "source": str(raw.get("source") or ""), "version": version, "sha256": str(raw.get("sha256") or ""),
             "content_sha256": content_sha, "trust": trust, "trust_declared": raw.get("trust"), "trust_reason": why, "files": files,
             "commands": [str(x) for x in raw.get("commands") or []], "mcp": mcp, "hooks": list(raw.get("hooks") or []),
             "permissions": [t for t in raw.get("permissions") or [] if isinstance(t, str)], "allowed_tools": [str(t) for t in raw.get("allowed_tools") or []],
             "tools_class": {t: iscan.classify_tool(t) for t in tools}, "network": [str(x) for x in raw.get("network") or []],
             "tokens": tk, "depends": deps, "auto": bool(raw.get("auto")), "dir": raw.get("dir"), "update": upd,
             "pinned": True, "auto_update": False, "requested_by": str(env.get("requested_by") or "human")}
        c["scan"] = iscan.scan_component(c, bl)
        if scope == "user" and any(f["path"].startswith(("..", "/")) for f in files):
            raise InstallError("ruta fuera del ámbito")
        norm.append(c)
        blobs[cid] = bl
        if upd:
            warnings.append(f"{cid}: actualiza {upd['from_version']} → {version}")
        if tk.get("estimated"):
            warnings.append(f"{cid}: coste en contexto estimado (no declarado por el origen)")
        if trust in ("comunidad", "local"):
            warnings.append(f"{cid}: confianza «{trust}» ({why})")
    danger = sorted(f"{c['id']}:{t}" for c in norm for t, k in c["tools_class"].items() if k == "danger")
    quarantined = [c["id"] for c in norm if c["trust"] != "integrada" and c["scan"]["verdict"] == "peligroso"]
    view_for_fp = {"scope": scope, "root": str(root), "project": project, "components": [
        {k: v for k, v in c.items() if k not in ("scan",)} | {"files": [{k: v for k, v in f.items() if k not in ("diff", "diff_truncated", "binary")} for f in c["files"]]}
        for c in norm]}
    fp = _h(view_for_fp)
    final_fp = _h(sorted((f["path"], f["sha256"]) for c in norm for f in c["files"]))
    pid = f"p-{uuid.uuid4().hex[:12]}"
    pub = {"id": pid, "fingerprint": fp, "files_fingerprint": final_fp, "scope": scope, "root": str(root), "project": project, "status": "quarantined" if quarantined else "planned",
           "components": norm, "warnings": warnings, "quarantined": quarantined,
           "approvals_required": {"human": True, "dangerous_tools": danger},
           "totals": {"components": len(norm), "files": sum(len(c["files"]) for c in norm), "commands": sum(len(c["commands"]) + len(c["mcp"]) + len(c["hooks"]) for c in norm),
                      "tokens_always": None if any(c["tokens"].get("always") is None for c in norm) else sum(c["tokens"]["always"] for c in norm),
                      "tokens_on_demand": sum(int(c["tokens"].get("on_demand") or 0) for c in norm)},
           "requested_by": str(env.get("requested_by") or "human"), "created_at": time.time()}
    pub["text"] = render_text(pub)
    if env.get("persist", True):
        nonce = uuid.uuid4().hex + uuid.uuid4().hex[:8]                  # S-02: solo se devuelve aquí; en disco queda su huella
        rec = {**pub, "nonce_sha256": hashlib.sha256(nonce.encode()).hexdigest(), "nonce_expires": time.time() + NONCE_TTL, "payload": {cid: {p: base64.b64encode(b).decode() for p, b in fs.items()} for cid, fs in blobs.items()}}
        with locked(sd / "lock"):
            _save(sd, rec)
            if quarantined:
                qid = iq.quarantine(sd, plan_id=pid, components=norm, blobs=blobs, reason="el escaneo halló riesgos graves en un paquete que no es integrado")
                pub["quarantine_id"] = rec["quarantine_id"] = qid
                _save(sd, rec)
        pub["nonce"] = nonce
        pub["nonce_ttl"] = NONCE_TTL
    return pub


def render_text(p: dict) -> str:
    """Vista previa legible. Los comandos y las líneas MCP salen LITERALES, una por línea."""
    L = [f"PLAN {p['id']} · ámbito {p['scope']} · {p['root']}", f"huella {p['fingerprint']}"]
    if p.get("status") == "quarantined":
        L.append(f"!! EN CUARENTENA: {', '.join(p['quarantined'])} (inerte; no se puede aprobar)")
    for c in p["components"]:
        L.append(f"\n[{c['kind']}] {c['id']} {c['version']} · confianza {c['trust']} · origen {c['source'] or '-'} · huella {c['content_sha256'][:16]}")
        for f in c["files"]:
            L.append(f"  {f['action']:<9} {f['path']} ({f['size']} B, {f['sha256'][:12]})" + (" [compartido]" if f["shared"] and f["action"] != "create" else ""))
            if f["diff"]:
                L += ["    " + x for x in f["diff"].splitlines()[:60]]
        L += [f"  COMANDO: {x}" for x in c["commands"]]
        L += [f"  MCP {m['name']}: {m['line']}" for m in c["mcp"]]
        L += [f"  HOOK: {json.dumps(h, ensure_ascii=False)}" for h in c["hooks"]]
        L += [f"  HERRAMIENTA {t} [{k}]" + (" — PELIGROSA: aprobación aparte" if k == "danger" else "") for t, k in c["tools_class"].items()]
        L += [f"  RED: {x}" for x in c["network"]]
        L.append(f"  tokens: siempre {c['tokens'].get('always', '?')} · bajo demanda {c['tokens'].get('on_demand')}" + (" (estimado)" if c["tokens"].get("estimated") else ""))
        if c["depends"]:
            L.append("  depende de: " + ", ".join(c["depends"]))
        L.append(f"  escaneo: {c['scan']['verdict']} ({len(c['scan']['findings'])} hallazgos)")
        L += [f"    - [{x['severity']}] {x['where']}: {x['message']}" for x in c["scan"]["findings"] if x["severity"] != "baja"][:20]
    L += [f"AVISO: {w}" for w in p["warnings"]]
    return "\n".join(L)


# ── aprobación ───────────────────────────────────────────────────────────────
def _fp_of(rec: dict) -> str:
    """Recalcula la huella desde lo guardado (detecta un registro de plan manipulado)."""
    cs = rec["components"]
    return _h({"scope": rec["scope"], "root": rec["root"], "project": rec["project"], "components": [
        {k: v for k, v in c.items() if k not in ("scan",)} | {"files": [{k: v for k, v in f.items() if k not in ("diff", "diff_truncated", "binary")} for f in c["files"]]}
        for c in cs]})


def approve(plan_id: str, fingerprint: str, by: str, *, nonce: str | None = None, dangerous: list[str] | None = None, state_dir=None) -> dict:
    """Solo una persona, con el código de un solo uso (`nonce`) que emitió plan(): se consume al aprobar y caduca. `dangerous`: lista EXACTA de «componente:herramienta» peligrosas que acepta (aprobación separada)."""
    sd = get_state_dir(state_dir)
    if not isinstance(by, str) or not _BY.match(by):
        raise InstallError("solo una persona puede aprobar: `by` debe ser «human:<quién>»")
    with locked(sd / "lock"):
        rec = _load(sd, plan_id)
        if rec["status"] == "quarantined":
            raise InstallError("el paquete está en cuarentena: no se puede aprobar")
        if rec["status"] != "planned":
            raise InstallError(f"el plan está en estado {rec['status']}")
        if time.time() - rec["created_at"] > PLAN_TTL:
            raise InstallError("el plan caducó: vuelve a planificar")
        stored = rec.get("nonce_sha256")
        if not stored or not isinstance(nonce, str) or not nonce:
            raise InstallError("falta el código de aprobación de un solo uso (nonce) del plan")
        if time.time() > float(rec.get("nonce_expires") or 0):
            raise InstallError("el código de aprobación caducó: vuelve a planificar")
        if not hmac.compare_digest(hashlib.sha256(nonce.encode()).hexdigest(), str(stored)):
            raise InstallError("código de aprobación no válido")
        real = _fp_of(rec)
        if real != rec["fingerprint"] or not hmac.compare_digest(str(fingerprint), real):
            raise InstallError("la huella no coincide con el plan: revísalo de nuevo")
        need = rec["approvals_required"]["dangerous_tools"]
        if sorted(set(dangerous or [])) != need:
            raise InstallError(f"herramientas peligrosas: hace falta aprobarlas aparte y por su nombre: {need}")
        rec.update(status="approved", approval={"by": by, "at": time.time(), "dangerous": need}, nonce_sha256=None, nonce_used_at=time.time())
        _save(sd, rec)
    return {"ok": True, "plan_id": plan_id, "status": "approved", "fingerprint": real, "by": by}


# ── aplicar / verificar / revertir ───────────────────────────────────────────
def _write(store, cp: int, rel: str, data: bytes) -> dict:       # punto de inyección de fallos en las pruebas
    return store.write(cp, rel, data, "install")


def _missing_dirs(root: Path, rels: list[str]) -> list[str]:
    out = set()
    for r in rels:
        parts = r.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if not (root / d).exists():
                out.add(d)
    return sorted(out)


def verify(plan_id: str, *, state_dir=None) -> dict:
    sd = get_state_dir(state_dir)
    rec = _load(sd, plan_id)
    root, bad = Path(rec["root"]), []
    for c in rec["components"]:
        for f in c["files"]:
            cur = im.file_sha(root / f["path"])
            if cur != f["sha256"]:
                bad.append({"path": f["path"], "expected": f["sha256"], "current": cur})
    applied = _h(sorted((f["path"], im.file_sha(root / f["path"])) for c in rec["components"] for f in c["files"]))
    m = im.load_manifest(sd, rec["install_id"]) if rec.get("install_id") else None
    ok = not bad and applied == rec["files_fingerprint"] and bool(m and m.get("status") == "installed")
    return {"ok": ok, "mismatches": bad, "applied_fingerprint": applied, "planned_fingerprint": rec["files_fingerprint"], "manifest": bool(m)}


def _undo(sd: Path, rec: dict, force: bool) -> dict:
    root = Path(rec["root"])
    store = im.vstore(root, sd)
    out = {"restored": [], "conflicts": []}
    if rec.get("cp"):
        try:
            r = store.restore(rec["cp"], force=force)
            out = {"restored": r["restored"], "conflicts": r["conflicts"]}
        except VersionError:                                      # el punto no tiene cambios (fallo antes de escribir)
            pass
    if not out["conflicts"]:
        if not rec.get("superseded"):                              # una actualización no creó esas carpetas: son de la instalación anterior
            im.rm_empty_dirs(root, rec.get("created_dirs") or [])
        if rec.get("install_id"):
            mp = im.manifest_path(sd, rec["install_id"])
            if mp.exists():
                mp.unlink()
        for old in rec.get("superseded") or []:                    # IN-07/actualizar: la instalación anterior vuelve a estar vigente
            im.save_manifest(sd, old)
    return out


def _mfile(f: dict, old: dict | None) -> dict:
    """Entrada de archivo del manifiesto. Al actualizar, `created`/`previous_sha256` vienen de la instalación sustituida: desinstalar vuelve al estado original."""
    if old is not None:
        return {"path": f["path"], "sha256": f["sha256"], "created": old.get("created"), "previous_sha256": old.get("previous_sha256"),
                "shared": f["shared"] or bool(old.get("shared")), "data": f["data"]}
    return {"path": f["path"], "sha256": f["sha256"], "created": f["before_sha256"] is None, "previous_sha256": f["before_sha256"],
            "shared": f["shared"], "data": f["data"]}


@_y_invalida
def apply(plan_id: str, *, state_dir=None) -> dict:
    sd = get_state_dir(state_dir)
    steps: list[str] = []
    with locked(sd / "lock"):
        rec = _load(sd, plan_id)
        if rec["status"] == "installed":
            return {"ok": True, "status": "installed", "install_id": rec["install_id"], "already": True}
        if rec["status"] != "approved" or not rec.get("approval", {}).get("by", "").startswith("human:"):
            raise InstallError("el plan no está aprobado por una persona")
        if _fp_of(rec) != rec["fingerprint"]:
            raise InstallError("el plan fue alterado después de aprobarse")
        root = Path(rec["root"])
        files = [(c, f) for c in rec["components"] for f in c["files"]]
        for _c, f in files:                                       # lo aprobado se planeó sobre ESTE estado del disco
            t = _check_target(root, f["path"], sd)
            if im.file_sha(t) != f["before_sha256"]:
                raise InstallError(f"el archivo cambió desde que se planeó: {f['path']}; vuelve a planificar")
            try:                                                  # AUD-S: el payload guardado debe ser el que se aprobó (TOCTOU plan→apply)
                _b = base64.b64decode(rec["payload"][_c["id"]][f["path"]])
            except Exception:                                     # noqa: BLE001
                raise InstallError(f"payload ilegible: {f['path']}") from None
            if not hmac.compare_digest(hashlib.sha256(_b).hexdigest(), str(f["sha256"]).lower()):
                raise InstallError(f"el contenido guardado no coincide con lo aprobado: {f['path']}")
        iid = f"i-{uuid.uuid4().hex[:12]}"
        created_dirs = _missing_dirs(root, [f["path"] for _c, f in files])
        old_ms = {c["update"]["from_install"]: im.load_manifest(sd, c["update"]["from_install"]) for c in rec["components"] if c.get("update")}
        old_ms = {k: v for k, v in old_ms.items() if v and v.get("status") == "installed"}
        old_files = {(m["root"], c["kind"], c["id"], f["path"]): f for m in old_ms.values() for c in m["components"] for f in c["files"]}
        for m in old_ms.values():                                   # las carpetas que creó la instalación que se sustituye siguen siendo de esta
            created_dirs = sorted(set(created_dirs) | set(m.get("created_dirs") or []))
        store = im.vstore(root, sd)
        cp = store.begin("install", plan_id, f"instalar {plan_id}")
        rec.update(status="applying", cp=cp, install_id=iid, created_dirs=created_dirs)
        _save(sd, rec)
        steps.append("checkpoint")
        try:
            for _c, f in files:
                _write(store, cp, f["path"], base64.b64decode(rec["payload"][_c["id"]][f["path"]]))
            steps.append("write")
            m = {"schema": im.SCHEMA, "install_id": iid, "plan_id": plan_id, "status": "installed", "fingerprint": rec["fingerprint"],
                 "scope": rec["scope"], "root": rec["root"], "project": rec["project"], "installed_at": time.time(),
                 "approved_by": rec["approval"]["by"], "approved_at": rec["approval"]["at"], "dangerous_approved": rec["approval"]["dangerous"],
                 "checkpoint": {"cp": cp, "store": str(store.dir)}, "created_dirs": created_dirs, "disabled_projects": [],
                 "components": [{k: v for k, v in c.items() if k not in ("files",)} | {
                     "provenance": {"source": c["source"], "version": c["version"], "sha256": c["sha256"], "content_sha256": c["content_sha256"],
                                    "trust": c["trust"], "trust_declared": c["trust_declared"], "requested_by": c["requested_by"],
                                    "approved_by": rec["approval"]["by"]},
                     "files": [_mfile(f, old_files.get((rec["root"], c["kind"], c["id"], f["path"]))) for f in c["files"]]} for c in rec["components"]]}
            im.save_manifest(sd, m)
            steps.append("manifest")
            rec["superseded"] = [json.loads(json.dumps(o)) for o in old_ms.values()]
            rec["status"] = "installed"
            _save(sd, rec)
            v = verify(plan_id, state_dir=sd)
            if not v["ok"]:
                raise InstallError(f"la verificación posterior falló: {v['mismatches'][:3]}")
            steps.append("verify")
            for old in old_ms.values():                              # actualizar: el manifiesto antiguo queda SUSTITUIDO, no vigente con los mismos archivos
                keep = [c for c in old["components"] if not any((c["kind"], c["id"]) == (n["kind"], n["id"]) for n in rec["components"])]
                if keep:
                    im.save_manifest(sd, {**old, "components": keep})
                else:
                    im.save_manifest(sd, {**old, "status": "superseded", "superseded_by": iid, "superseded_at": time.time()})
            if old_ms:
                steps.append("supersede")
        except BaseException as e:                                # CUALQUIER fallo restaura el estado previo
            rec["status"] = "applying"
            und = _undo(sd, rec, force=True)
            rec.update(status="rolled_back" if not und["conflicts"] else "failed", error=f"{type(e).__name__}: {e}"[:300], install_id=None)
            _save(sd, rec)
            im.close_stores()
            if isinstance(e, KeyboardInterrupt):
                raise
            return {"ok": False, "status": rec["status"], "error": rec["error"], "steps": steps, "restored": und["restored"], "conflicts": und["conflicts"]}
    im.close_stores()
    return {"ok": True, "status": "installed", "install_id": iid, "steps": steps + ["report"], "verify": v,
            "files": [f["path"] for _c, f in files], "components": [c["id"] for c in rec["components"]]}


@_y_invalida
def rollback(plan_id: str, *, force: bool = False, state_dir=None) -> dict:
    """Deshace una instalación (o una interrumpida) byte a byte. Si la persona editó algo después, devuelve `conflicts` y no toca nada."""
    sd = get_state_dir(state_dir)
    with locked(sd / "lock"):
        rec = _load(sd, plan_id)
        if rec["status"] not in ("installed", "applying"):
            raise InstallError(f"nada que revertir: el plan está {rec['status']}")
        und = _undo(sd, rec, force)
        if not und["conflicts"]:
            rec.update(status="rolled_back", install_id=None)
            _save(sd, rec)
        im.close_stores()
        return {"ok": not und["conflicts"], "status": rec["status"], **und}


def get_plan(plan_id: str, *, state_dir=None) -> dict:
    rec = _load(get_state_dir(state_dir), plan_id)
    return {k: v for k, v in rec.items() if k not in ("payload", "nonce_sha256")}
