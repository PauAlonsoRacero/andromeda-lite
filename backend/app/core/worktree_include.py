"""core/worktree_include.py — CC-28: `.worktreeinclude`, archivos locales ELEGIDOS que se copian a un worktree.

Un worktree nuevo solo trae lo versionado. Lo ignorado (p. ej. `.env.example.local`, `config/local.toml`, cachés de modelos) no viaja.
`.worktreeinclude` (en la raíz del repositorio, versionable) lista, una por línea, lo que SÍ debe copiarse. Reglas:

  · Lista blanca: solo se copia lo que una línea nombra. Nada de «todo lo ignorado».
  · Secretos: `.env`, `.env.*`, claves, credenciales y tokens NO se copian por un comodín. Solo si una línea los nombra EXACTAMENTE
    (sin `*` ni `?`): «lista explícita». `.git/`, `.ssh/` y similares no se copian nunca.
  · Rutas validadas: sin absolutas, sin `..`, sin unidades de Windows, sin enlaces simbólicos (ni el archivo ni sus carpetas),
    siempre dentro del origen y del destino; lo que no cumple se rechaza y se muestra, no se «arregla».
  · Topes: líneas, archivos (200), tamaño por archivo (5 MB) y total (50 MB). Lo que ya existe en el destino (versionado) no se pisa.
  · Vista previa antes de copiar; el manifiesto guarda SHA-256 de lo copiado para limpiar solo lo que sigue intacto.
  · Un texto de este archivo nunca concede permisos: es una lista de rutas, no instrucciones.
Sin dependencias, sin git: funciona igual en carpetas sin repositorio.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
from pathlib import Path, PurePosixPath

FILENAME = ".worktreeinclude"
MAX_LINES = 200
MAX_LINE = 200
MAX_FILES = 200
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_WALK = 50_000
_ID = re.compile(r"^[0-9a-f]{12,64}$")
_WILD = re.compile(r"[*?\[]")

# Nunca, ni con lista explícita.
_NEVER = (".git", ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".hg", ".svn")
# Secretos: solo con lista explícita exacta.
_SECRET_NAMES = (".env", ".env.*", "*.env", ".envrc", ".npmrc", ".pypirc", ".netrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
                 "id_rsa*", "id_ed25519*", "id_ecdsa*", "credentials*", "*secret*", "*token*", "*password*", "*.kdbx", "service-account*.json",
                 "auth.json", "*.keystore")
_SKIP_DIRS = (".git", "node_modules", "__pycache__", ".venv", "venv", ".andromeda-worktrees")


def parse(text: str) -> tuple[list[str], list[dict]]:
    """Devuelve (patrones válidos, rechazadas[{line, reason}]). Comentarios `#` y líneas vacías se ignoran; `!` no se admite."""
    pats: list[str] = []
    bad: list[dict] = []
    for n, raw in enumerate(str(text or "").splitlines()[:MAX_LINES * 2], 1):
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        if len(pats) + len(bad) >= MAX_LINES:
            bad.append({"line": n, "text": "", "reason": "demasiadas líneas"})
            break
        why = _why_bad(ln)
        if why:
            bad.append({"line": n, "text": ln[:80], "reason": why})
        else:
            pats.append(ln.replace("\\", "/"))
    return pats, bad


def _why_bad(ln: str) -> str:
    if len(ln) > MAX_LINE or "\x00" in ln or any(ord(c) < 32 for c in ln):
        return "línea no válida"
    p = ln.replace("\\", "/")
    if ln.startswith("!"):
        return "las negaciones no se admiten (la lista es blanca)"
    if p.startswith(("~", "//")) or re.match(r"^[A-Za-z]:", p):          # `/x` solo ancla a la raíz del repositorio (como gitignore)
        return "ruta absoluta o de usuario"
    if ".." in PurePosixPath(p).parts:
        return "sale del repositorio (..)"
    if p.strip("/") in ("", "*", "**", "**/*"):
        return "demasiado amplio: nombra lo que quieres copiar"
    first = PurePosixPath(p.lstrip("/")).parts[:1]
    if first and first[0] in _NEVER:
        return "carpeta que nunca se copia"
    return ""


def _regex(pat: str) -> re.Pattern:
    """Subconjunto de gitignore: `*` (sin /), `**`, `?`, `dir/` = todo lo de dentro, `/x` ancla; sin `/` coincide en cualquier nivel."""
    anchored = pat.startswith("/") or "/" in pat.rstrip("/")
    dir_only = pat.endswith("/")
    p = pat.strip("/")
    out, i = "", 0
    while i < len(p):
        c = p[i]
        if p[i:i + 3] == "**/":
            out += "(?:.*/)?"; i += 3
        elif p[i:i + 2] == "**":
            out += ".*"; i += 2
        elif c == "*":
            out += "[^/]*"; i += 1
        elif c == "?":
            out += "[^/]"; i += 1
        else:
            out += re.escape(c); i += 1
    pref = "" if anchored else "(?:.*/)?"
    return re.compile(rf"^{pref}{out}{'/.*' if dir_only else '(?:/.*)?'}$")


def _is_secret(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1].lower()
    return any(fnmatch.fnmatch(name, s) for s in _SECRET_NAMES)


def _never(rel: str) -> bool:
    return any(part in _NEVER for part in PurePosixPath(rel).parts)


def _has_link(root: Path, rel: str) -> bool:
    cur = root
    for part in PurePosixPath(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def plan(src: Path, dest: Path, text: str | None = None) -> dict:
    """Vista previa: qué se copiaría y qué se descarta (con motivo). No escribe nada. `text` None → lee `<src>/.worktreeinclude`."""
    src, dest = Path(src).resolve(), Path(dest).resolve()
    if not src.is_dir() or not dest.is_dir():
        raise ValueError("origen o destino no existe")
    if src == dest:
        raise ValueError("origen y destino son la misma carpeta")
    if text is None:
        f = src / FILENAME
        try:
            text = f.read_text(encoding="utf-8", errors="replace")[:64 * 1024] if f.is_file() and not f.is_symlink() else ""
        except OSError:
            text = ""
    pats, bad = parse(text)
    regs = [(p, _regex(p), not _WILD.search(p)) for p in pats]
    items: list[dict] = []
    seen: set[str] = set()
    walked = 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not (Path(dirpath) / d).is_symlink())
        for fn in sorted(filenames):
            walked += 1
            if walked > MAX_WALK:
                bad.append({"line": 0, "text": "", "reason": f"árbol demasiado grande: se miraron {MAX_WALK} archivos"})
                break
            rel = (Path(dirpath) / fn).relative_to(src).as_posix()
            if rel == FILENAME or rel in seen:
                continue
            hit = [(p, exact) for p, rx, exact in regs if rx.match(rel)]
            if not hit:
                continue
            seen.add(rel)
            explicit = any(exact and (p.lstrip("/") == rel) for p, exact in hit)
            it = {"path": rel, "action": "copy", "reason": "", "size": 0, "secret": _is_secret(rel)}
            fp = src / rel
            if _never(rel):
                it.update(action="skip", reason="carpeta que nunca se copia")
            elif it["secret"] and not explicit:
                it.update(action="skip", reason="posible secreto: solo se copia si una línea lo nombra exactamente (sin comodines)")
            elif _has_link(src, rel) or not fp.is_file():
                it.update(action="skip", reason="enlace simbólico o no es un archivo")
            else:
                try:
                    sz = fp.stat().st_size
                except OSError:
                    sz = -1
                it["size"] = max(sz, 0)
                tgt = dest / rel
                if sz < 0:
                    it.update(action="skip", reason="ilegible")
                elif sz > MAX_FILE_BYTES:
                    it.update(action="skip", reason="supera 5 MB")
                elif tgt.exists() or tgt.is_symlink():
                    it.update(action="skip", reason="ya existe en el destino (no se pisa)")
                elif dest not in (dest / rel).resolve().parents:
                    it.update(action="skip", reason="la ruta sale del destino")
                elif len([i for i in items if i["action"] == "copy"]) >= MAX_FILES:
                    it.update(action="skip", reason="supera el tope de 200 archivos")
                elif total + sz > MAX_TOTAL_BYTES:
                    it.update(action="skip", reason="supera el tope total de 50 MB")
                else:
                    total += sz
                    if it["secret"]:
                        it["reason"] = "secreto copiado por lista explícita"
            items.append(it)
        else:
            continue
        break
    for p, _rx, _e in regs:                                           # líneas que no coincidieron con nada: se muestran
        if not any(_regex(p).match(i["path"]) for i in items):
            bad.append({"line": 0, "text": p[:80], "reason": "no coincide con ningún archivo"})
    fp = hashlib.sha256(json.dumps([(i["path"], i["action"], i["size"]) for i in items], sort_keys=True).encode()).hexdigest()[:16]
    return {"items": items, "rejected": bad, "copy": sum(1 for i in items if i["action"] == "copy"),
            "bytes": total, "fingerprint": fp, "has_file": bool(pats or bad)}


def apply(src: Path, dest: Path, fingerprint: str, manifest_dir: Path, text: str | None = None) -> dict:
    """Copia lo previsualizado. Exige la huella de la vista previa: si algo cambió entremedias, se rechaza."""
    pl = plan(src, dest, text)
    if fingerprint != pl["fingerprint"]:
        raise ValueError("el origen cambió desde la vista previa: vuelve a previsualizar")
    src, dest = Path(src).resolve(), Path(dest).resolve()
    copied: list[dict] = []
    for it in pl["items"]:
        if it["action"] != "copy":
            continue
        s, t = src / it["path"], dest / it["path"]
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(s, t)
        copied.append({"path": it["path"], "sha256": hashlib.sha256(t.read_bytes()).hexdigest()})
    man = {"dest": str(dest), "src": str(src), "files": copied}
    mdir = Path(manifest_dir)
    mdir.mkdir(parents=True, exist_ok=True)
    mid = hashlib.sha256(str(dest).encode()).hexdigest()[:16]
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(mdir / f"{mid}.json", man, ensure_ascii=False, indent=1)
    return {"copied": [c["path"] for c in copied], "manifest": mid, "rejected": pl["rejected"]}


def cleanup_plan(dest: Path, manifest_dir: Path, *, src_text: str | None = None, src: Path | None = None) -> dict:
    """Huérfanos: archivos que copiamos, que siguen intactos (misma huella) y que ya no figuran en la lista. Solo los intactos se
    pueden borrar: lo que la persona editó se queda y se avisa."""
    dest = Path(dest).resolve()
    mf = Path(manifest_dir) / f"{hashlib.sha256(str(dest).encode()).hexdigest()[:16]}.json"
    if not mf.is_file():
        return {"orphans": [], "kept": [], "manifest": None}
    try:
        man = json.loads(mf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"orphans": [], "kept": [], "manifest": None}
    vivos: set[str] = set()
    if src is not None or src_text is not None:
        try:
            s = Path(src) if src is not None else Path(man["src"])
            pats, _ = parse(src_text if src_text is not None else ((s / FILENAME).read_text(encoding="utf-8", errors="replace") if (s / FILENAME).is_file() else ""))
            rx = [_regex(p) for p in pats]
            vivos = {f["path"] for f in man["files"] if any(r.match(f["path"]) for r in rx)}
        except (OSError, KeyError):
            vivos = set()
    orphans, kept = [], []
    for f in man.get("files", []):
        rel = str(f.get("path", ""))
        if rel in vivos or ".." in PurePosixPath(rel).parts or rel.startswith("/"):
            continue
        t = dest / rel
        try:
            if t.is_symlink() or not t.is_file() or dest not in t.resolve().parents:
                continue
            ok = hashlib.sha256(t.read_bytes()).hexdigest() == f.get("sha256")
        except OSError:
            continue
        (orphans if ok else kept).append(rel)
    return {"orphans": orphans, "kept": kept, "manifest": mf.name}


def cleanup(dest: Path, manifest_dir: Path, confirm: bool, *, src: Path | None = None) -> dict:
    """Borra los huérfanos intactos solo con `confirm=True` (la vista previa es `cleanup_plan`)."""
    pl = cleanup_plan(dest, manifest_dir, src=src)
    if not confirm:
        return {**pl, "removed": []}
    removed = []
    for rel in pl["orphans"]:
        try:
            (Path(dest).resolve() / rel).unlink()
            removed.append(rel)
        except OSError:
            pass
    return {**pl, "removed": removed}
