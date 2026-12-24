"""Importar (ECO-05): copia SOLO lo seguro, deja apagado lo demás, guarda un manifiesto y se puede revertir."""
from __future__ import annotations

import io
import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from app import plugins as pl
from app.platform_support.fsutil import atomic_write_json, atomic_write_text
from app.importers import scan, sessions
from app.skills import spec

_ID = re.compile(r"^[0-9a-f]{12}$")
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _dir(data: Path) -> Path:
    return Path(data) / "imports"


def list_imports(data: Path) -> list[dict]:
    out = []
    for f in sorted(_dir(data).glob("*.json")) if _dir(data).is_dir() else []:
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({k: m.get(k) for k in ("import_id", "plugin_id", "created_at", "root_name", "counts", "activated")})
    return sorted(out, key=lambda m: m.get("created_at") or "")


def extract_zip(data: bytes, dest_parent: Path) -> Path:
    """Extrae un ZIP arbitrario a una carpeta NUEVA. Rechaza rutas fuera, absolutas, enlaces, bombas y exceso de tamaño."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _extract_archive(archive, dest_parent)
    except (zipfile.BadZipFile, FileExistsError, NotImplementedError, RuntimeError) as exc:
        raise ValueError("el archivo no es un .zip válido") from exc


def _extract_archive(z: zipfile.ZipFile, dest_parent: Path) -> Path:
    infos = [i for i in z.infolist() if not i.is_dir()]
    if not infos or len(infos) > spec.ZIP_MAX_FILES:
        raise ValueError("el .zip está vacío o tiene demasiados archivos")
    total = 0
    for i in infos:
        n = i.filename.replace("\\", "/")
        if n.startswith("/") or ".." in PurePosixPath(n).parts or re.match(r"^[A-Za-z]:", n):
            raise ValueError(f"ruta peligrosa en el .zip: {i.filename}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError(f"enlace simbólico no permitido: {i.filename}")
        if i.file_size > spec.ZIP_MAX_FILE or (i.compress_size and i.file_size / max(i.compress_size, 1) > spec.ZIP_MAX_RATIO and i.file_size > 1_000_000):
            raise ValueError(f"archivo demasiado grande o relación de compresión sospechosa: {i.filename}")
        total += i.file_size
    if total > spec.ZIP_MAX_TOTAL:
        raise ValueError("el contenido descomprimido es demasiado grande")
    dest = Path(dest_parent) / uuid.uuid4().hex[:12]
    dest.mkdir(parents=True)
    base = dest.resolve()
    extracted = 0
    try:
        for i in infos:
            t = (dest / i.filename.replace("\\", "/")).resolve()
            if base not in t.parents:
                raise ValueError("ruta fuera de la carpeta")
            t.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with z.open(i) as source, t.open("xb") as target:
                while chunk := source.read(64 * 1024):
                    written += len(chunk)
                    extracted += len(chunk)
                    if written > spec.ZIP_MAX_FILE or extracted > spec.ZIP_MAX_TOTAL:
                        raise ValueError("el contenido descomprimido es demasiado grande")
                    target.write(chunk)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


def apply(root: Path, data: Path, *, activate: bool = False) -> dict:
    """Importa lo seguro. `activate` enciende el plugin importado (sus skills); NUNCA aprueba MCP ni activa hooks/scripts."""
    from app.mcp import imported
    root = Path(root)
    if not root.is_dir():
        raise ValueError("la carpeta de origen no existe")
    data = Path(data)
    hs: list = []
    eff, items, sources = scan._collect(root, hs)
    if not items:
        raise ValueError("no se ha encontrado nada que importar")
    prev = scan.preview(root)
    import_id = prev["fingerprint"][:12]
    mf = _dir(data) / f"{import_id}.json"
    if mf.exists():
        m = json.loads(mf.read_text(encoding="utf-8"))
        return {"import_id": import_id, "plugin_id": m.get("plugin_id"), "already": True, "activated": bool(m.get("activated")),
                "report": {"items": m["items"], "counts": m["counts"]}, "mcp_added": m.get("mcp_added", []), "sessions": m.get("sessions", [])}
    pid = f"imp-{import_id[:8]}"
    work = [i for i in items if i["status"] in ("safe", "disabled") and i["kind"] in ("skill", "agent", "command", "style", "script", "hook")]
    plugin_dir = None
    if work:
        tmp = data / "plugins" / f".tmp-{pid}"
        shutil.rmtree(tmp, ignore_errors=True)
        (tmp / ".claude-plugin").mkdir(parents=True)
        hooks: dict = {}
        for it in work:
            k = it["kind"]
            if k == "skill":
                dst = tmp / "skills" / it["name"]
                # SA3-04: los enlaces no se copian (ni su destino): el escáner tampoco los leyó
                shutil.copytree(it["_abs"], dst, ignore=lambda d, names: [n for n in names if n == "scripts" or (Path(d) / n).is_symlink()
                                                                          or spec.is_script((Path(d).relative_to(it["_abs"]) / n).as_posix())],
                                symlinks=True)
            elif k in ("agent", "command", "style"):
                (tmp / it["_sub"]).mkdir(exist_ok=True)
                shutil.copy2(it["_abs"], tmp / it["_sub"] / it["_abs"].name)
            elif k == "script":
                t = tmp / "_desactivados" / "scripts" / it["_skill"] / it["_rel"]
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(it["_abs"], t)
            elif k == "hook":
                hooks[it["name"]] = it["_data"]
        if hooks:
            (tmp / "_desactivados").mkdir(exist_ok=True)
            atomic_write_json(tmp / "_desactivados" / "hooks.json", hooks, ensure_ascii=False, indent=1)
        atomic_write_json(tmp / ".claude-plugin" / "plugin.json", {
            "name": pid, "displayName": f"Importado de {eff.name}"[:60], "description": "Importado de otra herramienta. Skills revisadas por el escáner; "
            "scripts, hooks y servidores MCP quedan apagados.", "version": "1.0.0"}, ensure_ascii=False, indent=1)
        atomic_write_json(tmp / ".claude-plugin" / "andromeda.json", {
            "source": "importado", "import_id": import_id, "modes": ["chat", "code"], "category": "other",
            "license": "ver los archivos originales", "upstream": "local", "quarantine": False}, ensure_ascii=False, indent=1)
        plugin_dir = data / "plugins" / pid
        shutil.rmtree(plugin_dir, ignore_errors=True)
        tmp.replace(plugin_dir)
        st = pl.load_state(data)
        st[pid] = {"enabled": bool(activate), "modes": ["chat", "code"]}
        pl.save_state(data, st)
    ses = []
    for it in items:
        if it["kind"] == "session" and it["status"] == "safe":
            rec = sessions.record(sessions.parse_jsonl(it["_abs"]), it["tool"], _SAFE.sub("-", it["name"])[:60], import_id)
            f = data / "imported_sessions" / f"{rec['id']}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(f, json.dumps(rec, ensure_ascii=False))
            ses.append(f.name)
    mcp_added: list[str] = []
    for src in ("claude", "cursor", "codex"):
        servers = {i["name"]: i["_raw"] for i in items if i["kind"] == "mcp" and i["status"] == "disabled" and i["_src"] == src}
        if servers:
            antes = set(imported.load()["servers"])
            mcp_added += [s for s in imported.add(src, servers)["added"] if s not in antes]
    clean = [{k: v for k, v in i.items() if not k.startswith("_")} for i in items]
    counts = prev["counts"]
    manifest = {"import_id": import_id, "plugin_id": pid if plugin_dir else None, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "root_name": eff.name, "counts": counts, "items": clean, "mcp_added": mcp_added, "sessions": ses, "activated": bool(activate and plugin_dir),
                "sources": sources}
    _dir(data).mkdir(parents=True, exist_ok=True)
    atomic_write_text(mf, json.dumps(manifest, ensure_ascii=False, indent=1))
    return {"import_id": import_id, "plugin_id": manifest["plugin_id"], "already": False, "activated": manifest["activated"],
            "report": {"items": clean, "counts": counts}, "mcp_added": mcp_added, "sessions": ses}


def revert(data: Path, import_id: str) -> dict:
    """Deshace una importación: borra el plugin, las sesiones y los servidores MCP que ELLA añadió (lo previo no se toca)."""
    from app.mcp import imported
    data = Path(data)
    if not _ID.match(str(import_id)):
        return {"ok": False, "error": "identificador no válido"}
    mf = _dir(data) / f"{import_id}.json"
    if not mf.is_file():
        return {"ok": False, "error": "importación desconocida"}
    m = json.loads(mf.read_text(encoding="utf-8"))
    removed: list[str] = []
    pid = m.get("plugin_id")
    if pid and re.fullmatch(r"imp-[0-9a-f]{8}", pid):
        d = data / "plugins" / pid
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
            removed.append(f"plugin:{pid}")
        st = pl.load_state(data)
        if st.pop(pid, None) is not None:
            pl.save_state(data, st)
    for name in m.get("sessions", []):
        f = data / "imported_sessions" / Path(name).name
        if f.is_file():
            f.unlink()
            removed.append(f"session:{f.stem}")
    for sid in m.get("mcp_added", []):
        if imported.remove(sid):
            removed.append(f"mcp:{sid}")
    mf.unlink()
    return {"ok": True, "removed": removed}
