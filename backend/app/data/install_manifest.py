"""core/install_manifest.py — IN-03: manifiesto por instalación, desinstalación limpia, poda de huérfanos y `doctor` de solo lectura.

Manifiesto (<estado>/manifests/<install_id>.json): por archivo ruta, SHA-256, creado/previo (para restaurar archivos compartidos),
origen, versión, ámbito, fecha y quién aprobó. Desinstalar quita SOLO lo registrado; un archivo que la persona modificó no se toca sin
`confirm_modified`; los compartidos recuperan su contenido previo (guardado en `version_store`); todo deja un punto de control deshacible.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
import time
from pathlib import Path

from app.platform_support import paths as _paths
import json
from app.platform_support.fsutil import atomic_write_json, locked
from app.data.version_store import VersionStore, VersionError

SCHEMA = 1
_ID = re.compile(r"^[ip]-[0-9a-f]{12}$")


class InstallError(Exception):
    pass


def get_state_dir(override=None) -> Path:
    return Path(override) if override else _paths.data_dir() / "install_tx"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha(p: Path) -> str | None:
    try:
        return sha(p.read_bytes()) if p.is_file() and not p.is_symlink() else None
    except OSError:
        return None


_STORES: dict = {}
_SG = threading.Lock()


def vstore(root: Path, sd: Path) -> VersionStore:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    k = (str(sd), str(root.resolve()))
    with _SG:
        st = _STORES.get(k)
        if st is None:
            h = hashlib.sha1(str(root.resolve()).encode(), usedforsecurity=False).hexdigest()[:16]
            st = _STORES[k] = VersionStore(root, Path(sd) / "versions" / h)
        return st


def close_stores() -> None:
    with _SG:
        for s in _STORES.values():
            s.close()
        _STORES.clear()


def rm_empty_dirs(root: Path, dirs: list[str]) -> list[str]:
    """Quita las carpetas que creó la instalación y han quedado vacías (de la más profunda a la más superficial)."""
    gone = []
    for d in sorted(set(dirs), key=lambda x: -x.count("/")):
        p = Path(root) / d
        try:
            if p.is_dir() and not p.is_symlink() and not any(p.iterdir()):
                p.rmdir()
                gone.append(d)
        except OSError:
            pass
    return gone


def _rj(p: Path):
    """Lectura JSON sin efectos (a diferencia de fsutil.read_json_or, no aparta archivos dañados: el doctor es de solo lectura)."""
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def manifest_path(sd: Path, iid: str) -> Path:
    if not _ID.match(str(iid)):
        raise InstallError("id de instalación no válido")
    return Path(sd) / "manifests" / f"{iid}.json"


def save_manifest(sd: Path, m: dict) -> None:
    atomic_write_json(manifest_path(sd, m["install_id"]), m, indent=1, sort_keys=True, default=str)


def load_manifest(sd: Path, iid: str) -> dict | None:
    p = manifest_path(sd, iid)
    return _rj(p)


def list_manifests(sd: Path, status: str | None = "installed") -> list[dict]:
    out = []
    d = Path(sd) / "manifests"
    for f in sorted(d.glob("i-*.json")) if d.is_dir() else []:
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if status is None or m.get("status") == status:
            out.append(m)
    return sorted(out, key=lambda m: m.get("installed_at") or 0)


def owners(sd: Path) -> dict[str, list[tuple[str, str]]]:
    """ruta absoluta → [(install_id, sha)] de las instalaciones vigentes."""
    out: dict[str, list] = {}
    for m in list_manifests(sd):
        root = m["root"]
        for c in m["components"]:
            for f in c["files"]:
                out.setdefault(os.path.normcase(os.path.join(root, f["path"])), []).append((m["install_id"], f["sha256"]))
    return out


def disabled_for(project: str | Path | None, *, state_dir: str | Path | None = None) -> dict:
    """Lo que las instalaciones vigentes tienen DESACTIVADO para ese proyecto (`disabled_projects` del manifiesto; lo escribe uninstall(project=…)).
    {"ids": {kind: {id, …}}, "paths": {ruta absoluta normalizada de cada archivo}}. Los cargadores (skills, plugins, MCP, hooks) lo consultan."""
    out: dict = {"ids": {}, "paths": set()}
    if not project:
        return out
    try:
        proj = str(Path(project).resolve())
        for m in list_manifests(get_state_dir(state_dir)):
            if proj not in {str(Path(x).resolve()) for x in (m.get("disabled_projects") or [])}:
                continue
            for c in m["components"]:
                ids = out["ids"].setdefault(c["kind"], set())
                ids.add(c["id"])
                ids.update(str(x.get("name")) for x in c.get("mcp") or [] if isinstance(x, dict))      # el servidor MCP se conoce por su nombre
                for f in c["files"]:
                    out["paths"].add(os.path.normcase(os.path.join(m["root"], f["path"])))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return out


def public(m: dict) -> dict:
    return {k: m.get(k) for k in ("install_id", "plan_id", "status", "scope", "root", "project", "installed_at", "approved_by", "approved_at",
                                  "disabled_projects", "uninstalled_at", "leftover")} | {
        "components": [{"kind": c["kind"], "id": c["id"], "version": c.get("version"), "source": c.get("source"), "trust": c.get("trust"),
                        "auto": bool(c.get("auto")), "files": len(c["files"])} for c in m["components"]]}


# ── desinstalación ───────────────────────────────────────────────────────────
def uninstall(install_id: str, *, dry_run: bool = True, keep_data: bool = False, project: str | None = None,
              confirm_modified: bool = False, state_dir: str | Path | None = None) -> dict:
    sd = get_state_dir(state_dir)
    with locked(sd / "lock"):
        m = load_manifest(sd, install_id)
        if not m or m.get("status") != "installed":
            raise InstallError("instalación no encontrada o ya desinstalada")
        root = Path(m["root"])
        proj = str(Path(project).resolve()) if project else None
        if proj and m["scope"] == "user":                 # «desactivar solo para este proyecto»: no se borra nada
            dis = sorted(set(m.get("disabled_projects") or []) | {proj})
            if not dry_run:
                m["disabled_projects"] = dis
                save_manifest(sd, m)
            return {"ok": True, "dry_run": dry_run, "mode": "disable-for-project", "project": proj, "disabled_projects": dis, "removed": [], "kept": []}
        if proj and m.get("project") and str(Path(m["project"]).resolve()) != proj:
            raise InstallError("esa instalación no pertenece a ese proyecto")
        later = [o for o in list_manifests(sd) if o["install_id"] != install_id and (o.get("installed_at") or 0) >= (m.get("installed_at") or 0)]
        later_paths = {os.path.normcase(os.path.join(o["root"], f["path"])): o["install_id"] for o in later for c in o["components"] for f in c["files"]}
        acts = []
        for c in reversed(m["components"]):
            for f in reversed(c["files"]):
                p = root / f["path"]
                cur = file_sha(p)
                a = {"path": f["path"], "component": c["id"], "sha256": f["sha256"], "current": cur}
                if f.get("data") and keep_data:
                    a["action"], a["why"] = "keep", "datos de la persona (--keep-data)"
                elif cur is None:
                    a["action"], a["why"] = "skip", "ya no existe"
                elif cur != f["sha256"] and os.path.normcase(str(p)) in later_paths:
                    a["action"], a["why"] = "keep", f"lo usa también {later_paths[os.path.normcase(str(p))]}"
                elif cur != f["sha256"] and not confirm_modified:
                    a["action"], a["why"] = "keep", "modificado por la persona: confirma para tocarlo"
                elif f.get("previous_sha256") and f["previous_sha256"] != cur:
                    a["action"], a["why"] = "restore", "recupera el contenido previo"
                elif f.get("previous_sha256"):
                    a["action"], a["why"] = "skip", "el contenido previo ya es el actual"
                else:
                    a["action"], a["why"] = "delete", "creado por la instalación"
                acts.append(a)
        report = {"ok": True, "dry_run": dry_run, "mode": "uninstall", "install_id": install_id, "actions": acts,
                  "removed": [a["path"] for a in acts if a["action"] in ("delete", "restore")], "kept": [a for a in acts if a["action"] == "keep"]}
        if dry_run:
            return report
        store = vstore(root, sd)
        cp = store.begin("uninstall", install_id, f"desinstalar {install_id}")
        try:
            for a in acts:
                if a["action"] == "delete":
                    store.delete(cp, a["path"], "uninstall")
                elif a["action"] == "restore":
                    prev = next(f["previous_sha256"] for c in m["components"] for f in c["files"] if f["path"] == a["path"])
                    store.write(cp, a["path"], store.get(prev), "uninstall")
            rm_empty_dirs(root, m.get("created_dirs") or [])
        except (VersionError, OSError):
            with contextlib.suppress(VersionError):
                store.restore(cp, force=True)
            raise
        m["status"], m["uninstalled_at"], m["uninstall_cp"] = "uninstalled", time.time(), cp
        m["leftover"] = [a["path"] for a in acts if a["action"] == "keep"]
        save_manifest(sd, m)
        return report


def prune(*, dry_run: bool = True, state_dir: str | Path | None = None) -> dict:
    """Quita las instalaciones automáticas (`auto`: dependencias) que ya no necesita ninguna otra."""
    sd = get_state_dir(state_dir)
    ms = list_manifests(sd)
    cand = []
    for m in ms:
        if not all(c.get("auto") for c in m["components"]):
            continue
        ids = {c["id"] for c in m["components"]}
        if not any(set(c.get("depends") or []) & ids for o in ms if o["install_id"] != m["install_id"] for c in o["components"]):
            cand.append(m["install_id"])
    res = [uninstall(i, dry_run=dry_run, state_dir=sd) for i in cand] if cand else []
    return {"ok": True, "dry_run": dry_run, "orphans": cand, "results": res}


# ── doctor (solo lectura) ────────────────────────────────────────────────────
def _owned_dir(c: dict) -> str | None:
    if c.get("dir"):
        return str(c["dir"]).strip("/")
    ds = {os.path.dirname(f["path"]) for f in c["files"]}
    if not ds or "" in ds:
        return None
    common = os.path.commonpath(list(ds)) if len(ds) > 1 else next(iter(ds))
    return common if common.count("/") >= 1 else None


def doctor(*, state_dir: str | Path | None = None) -> dict:
    """No modifica NADA (ni crea carpetas): faltantes, modificados, huérfanos creados a mano e instalaciones interrumpidas."""
    sd = get_state_dir(state_dir)
    issues: list[dict] = []
    ms = list_manifests(sd)
    known: dict[str, set[str]] = {}
    for m in list_manifests(sd, status=None):
        r = os.path.normcase(m["root"])
        for c in m["components"]:
            known.setdefault(r, set()).update(os.path.normcase(f["path"]) for f in c["files"])
        known.setdefault(r, set()).update(os.path.normcase(x) for x in (m.get("leftover") or []))
    for m in ms:
        root = Path(m["root"])
        if not root.is_dir():
            issues.append({"type": "missing_root", "install_id": m["install_id"], "path": str(root)})
            continue
        for c in m["components"]:
            for f in c["files"]:
                cur = file_sha(root / f["path"])
                if cur is None:
                    issues.append({"type": "missing", "install_id": m["install_id"], "component": c["id"], "path": f["path"]})
                elif cur != f["sha256"]:
                    issues.append({"type": "modified", "install_id": m["install_id"], "component": c["id"], "path": f["path"],
                                   "expected": f["sha256"], "current": cur})
            od = _owned_dir(c)
            if od and (root / od).is_dir() and not (root / od).is_symlink():
                n = 0
                for dp, _dn, fns in os.walk(root / od):
                    for fn in fns:
                        n += 1
                        rel = os.path.relpath(os.path.join(dp, fn), root).replace(os.sep, "/")
                        if n > 5000:
                            break
                        if os.path.normcase(rel) not in known.get(os.path.normcase(m["root"]), set()):
                            issues.append({"type": "orphan", "install_id": m["install_id"], "component": c["id"], "path": rel})
    pd = Path(sd) / "plans"
    for f in sorted(pd.glob("p-*.json")) if pd.is_dir() else []:
        p = _rj(f)
        if isinstance(p, dict) and p.get("status") == "applying":
            issues.append({"type": "interrupted", "plan_id": p.get("id"), "path": None})
    qd = Path(sd) / "quarantine"
    nq = len(list(qd.glob("q-*"))) if qd.is_dir() else 0
    by: dict[str, int] = {}
    for i in issues:
        by[i["type"]] = by.get(i["type"], 0) + 1
    return {"ok": not issues, "read_only": True, "installs": len(ms), "quarantined": nq, "issues": issues, "counts": by}
