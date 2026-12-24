"""index_store.py — índice estructural determinista de código por proyecto (IX-02). SQLite regenerable, sin dependencias nuevas.

Qué guarda (todo derivable del código: borrar el .db y reconstruir da EXACTAMENTE lo mismo, ver `dump()`):
  files    — ruta, SHA-256, lenguaje, estado (ok | unparsed | skipped) y motivo.
  symbols  — definiciones (clase/función/método/variable/interfaz/tipo/enum) con línea inicial/final y firma.
  refs     — llamadas y referencias con enclosing, receptor y NIVEL DE CONFIANZA de la resolución:
             extraida (el código lo dice: definido en el mismo archivo, importado con nombre, self.metodo…),
             inferida (un único candidato por nombre en el proyecto), ambigua (varios), sin_resolver (ninguno: builtin/externo).
  imports  — importaciones con el archivo al que resuelven (si es del proyecto).
Actualización incremental: por tamaño+mtime se salta lo no tocado; si cambió, SHA-256; si el hash es el mismo solo se refresca mtime.
La resolución se recalcula SOLO para los archivos cambiados y para las referencias cuyo nombre toca un símbolo añadido/borrado/cambiado.
Exclusión: .gitignore y .andromedaignore (subconjunto: *, **, ?, [], /, !, comentarios), más carpetas generadas/vendorizadas por defecto
y archivos con cabecera «generated / DO NOT EDIT» o minificados (se registran como `skipped`). Lo que no se puede analizar se registra
como `unparsed` con motivo y lo muestra `doctor_checks()`. Parsers: `PARSERS` (Python=ast, JS/TS=regex; sustituibles por tree-sitter).
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import posixpath
import re
import sqlite3
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 2
MAX_FILE_BYTES = 1_000_000
_BUSY_S = 10.0
_WAL = os.environ.get("ANDROMEDA_CODE_INDEX_WAL", "1").strip().lower() not in ("0", "false", "no", "off")
ENV_FLAG = "ANDROMEDA_CODE_INDEX"           # experimental: apagado de serie (la reversión es no activarlo / borrar el .db)

CONF_EXTRAIDA, CONF_INFERIDA, CONF_AMBIGUA, CONF_SIN = "extraida", "inferida", "ambigua", "sin_resolver"

DEFAULT_EXCLUDE_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".tox", ".nox", "dist", "build", ".next", ".nuxt",
    "target", "coverage", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode", ".andromeda", ".andromeda-worktrees", "bower_components",
    "vendor", "vendors", "third_party", "site-packages", ".eggs", ".cache", ".parcel-cache", ".svelte-kit", "out"})
_GEN_HEAD = re.compile(r"(?:^\s*(?:#|//|/\*|\*)\s*(?:code\s+)?generated\s+(?:by|with|from)\b|@generated|do not edit|auto-?generated|código generado)", re.I | re.M)
_SKIP_NAME = re.compile(r"(\.min\.(js|css)|\.bundle\.js|\.chunk\.js|-lock\.json|\.map)$", re.I)
LANG_BY_EXT = {".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js"}
JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


# ── tipos comunes de los extractores ────────────────────────────────────────────────────────────
@dataclass
class Sym:
    name: str
    qual: str
    kind: str
    line: int
    end: int
    sig: str
    parent: str


@dataclass
class Ref:
    name: str
    line: int
    kind: str          # call | ref
    encl: str          # qual del símbolo que la contiene ('' = nivel de módulo)
    recv: str          # receptor sin la llamada: 'self', 'os.path', '' …


@dataclass
class Imp:
    line: int
    module: str
    name: str          # '' = `import modulo`; '*' = `import * as alias`; 'default'
    alias: str


@dataclass
class Parsed:
    lang: str
    syms: list
    refs: list
    imps: list
    error: str | None


def _parse_py(text: str, path: str) -> Parsed:
    from app.code import index_py
    return index_py.parse(text, path)


def _parse_js(text: str, path: str) -> Parsed:
    from app.code import index_js
    return index_js.parse(text, path)


PARSERS = {"python": _parse_py, "js": _parse_js}      # punto de enchufe para tree-sitter: PARSERS["python"] = mi_parse(text, path)


# ── exclusión tipo .gitignore ───────────────────────────────────────────────────────────────────
def _glob_re(pat: str) -> re.Pattern:
    i, out, n = 0, "", len(pat)
    while i < n:
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                i += 2
                if pat[i:i + 1] == "/":
                    i += 1
                    out += "(?:.*/)?"
                else:
                    out += ".*"
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "[":
            j = pat.find("]", i + 1)
            if j < 0:
                out += re.escape(c)
            else:
                out += "[" + pat[i + 1:j].replace("\\", "\\\\") + "]"
                i = j
        else:
            out += re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


class Ignore:
    def __init__(self, root: Path):
        self.rules: list[tuple[re.Pattern, bool, bool, bool]] = []     # (regex, negada, solo_dir, anclada_o_con_barra)
        for nombre in (".gitignore", ".andromedaignore", ".andromeda/ignore"):       # CC2-09: lista propia (sintaxis .gitignore); la última manda
            try:
                lineas = (Path(root) / nombre).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for ln in lineas:
                ln = ln.rstrip()
                if not ln or ln.startswith("#"):
                    continue
                neg = ln.startswith("!")
                if neg:
                    ln = ln[1:]
                solo_dir = ln.endswith("/")
                ln = ln.rstrip("/")
                anclada = "/" in ln
                ln = ln.lstrip("/")
                if not ln:
                    continue
                try:
                    self.rules.append((_glob_re(ln), neg, solo_dir, anclada))
                except re.error:
                    continue

    def forces(self, rel: str) -> bool:
        """CC2-09: una regla negada (`!vendor/`) del propio proyecto reincluye una carpeta de DEFAULT_EXCLUDE_DIRS."""
        name = rel.rsplit("/", 1)[-1]
        return any(neg and (rx.match(rel) if anclada else rx.match(name)) for rx, neg, _sd, anclada in self.rules)

    def ignored(self, rel: str, is_dir: bool) -> bool:
        res = False
        partes = rel.split("/")
        for rx, neg, solo_dir, anclada in self.rules:
            if anclada:
                ok = bool(rx.match(rel)) and (is_dir or not solo_dir)
            else:
                ok = False
                for k, p in enumerate(partes):
                    es_ultimo = k == len(partes) - 1
                    if rx.match(p) and (not solo_dir or not es_ultimo or is_dir):
                        ok = True
                        break
            if ok:
                res = not neg
        return res


def default_db_path(root: Path) -> Path:
    try:
        from app.platform_support import paths
        base = Path(paths.data_dir())
    except Exception:                                    # noqa: BLE001
        base = Path(tempfile.gettempdir())
    h = hashlib.sha1(str(Path(root).resolve()).encode(), usedforsecurity=False).hexdigest()[:16]
    return base / "code_index" / f"{h}.db"


def enabled() -> bool:
    return os.environ.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


_SCHEMA = """
CREATE TABLE files(path TEXT PRIMARY KEY, sha TEXT, lang TEXT, size INTEGER, mtime_ns INTEGER, status TEXT, reason TEXT, nlines INTEGER);
CREATE TABLE symbols(path TEXT, name TEXT, qual TEXT, kind TEXT, line INTEGER, end_line INTEGER, sig TEXT, parent TEXT);
CREATE INDEX sym_name ON symbols(name); CREATE INDEX sym_path ON symbols(path);
CREATE TABLE refs(path TEXT, line INTEGER, name TEXT, kind TEXT, encl TEXT, recv TEXT, tpath TEXT, tqual TEXT, conf TEXT);
CREATE INDEX ref_name ON refs(name); CREATE INDEX ref_path ON refs(path);
CREATE TABLE imports(path TEXT, line INTEGER, module TEXT, name TEXT, alias TEXT, rpath TEXT);
CREATE INDEX imp_path ON imports(path);
"""


class CodeIndex:
    def __init__(self, root, db_path=None):
        self.root = Path(root).resolve()
        self.db_path = Path(db_path) if db_path else default_db_path(self.root)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = self._connect()
        self.db.row_factory = sqlite3.Row
        self._init()

    def _connect(self) -> sqlite3.Connection:
        """Conexión con busy_timeout (espera a un escritor en vez de fallar con «database is locked») y WAL cuando el sistema de archivos lo
        admite (lectores no bloqueados por el escritor). `check_same_thread=False`: las rutas HTTP abren en el bucle y trabajan en un hilo."""
        db = sqlite3.connect(str(self.db_path), timeout=_BUSY_S, check_same_thread=False)  # open_db-ok: índice regenerable; WAL opcional
        db.execute(f"PRAGMA busy_timeout={int(_BUSY_S * 1000)}")
        if _WAL:
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")          # con WAL no corrompe; solo puede perder el último commit si cae el sistema
            except sqlite3.Error:
                pass                                              # p. ej. unidad de red: se queda en el modo de siempre
        return db

    def close(self) -> None:
        try:
            self.db.close()
        except sqlite3.Error:
            pass

    def _init(self) -> None:
        v = self.db.execute("PRAGMA user_version").fetchone()[0]
        if v != SCHEMA_VERSION:
            for (t,) in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                self.db.execute(f"DROP TABLE IF EXISTS {t}")          # noqa: S608  # nosec B608 — nombre leído de sqlite_master
            self.db.executescript(_SCHEMA)
            self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self.db.commit()

    def reset(self) -> None:
        """Reversión: vacía el índice (es regenerable)."""
        self.db.close()
        for suf in ("", "-wal", "-shm"):
            try:
                Path(str(self.db_path) + suf).unlink()
            except OSError:
                pass
        self.db = self._connect()
        self.db.row_factory = sqlite3.Row
        self._init()

    # ── recorrido ─────────────────────────────────────────────────────────────────────────────
    def _scan(self) -> dict[str, tuple[int, int]]:
        ign = Ignore(self.root)
        out: dict[str, tuple[int, int]] = {}
        stack = [("", self.root)]
        while stack:
            rel, d = stack.pop()
            try:
                entradas = sorted(os.scandir(d), key=lambda e: e.name)
            except OSError:
                continue
            for e in entradas:
                r = f"{rel}/{e.name}" if rel else e.name
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if (e.name in DEFAULT_EXCLUDE_DIRS and not ign.forces(r)) or ign.ignored(r, True):
                            continue
                        stack.append((r, Path(e.path)))
                    elif e.is_file(follow_symlinks=False):
                        if os.path.splitext(e.name)[1].lower() not in LANG_BY_EXT or ign.ignored(r, False):
                            continue
                        st = e.stat()
                        out[r] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    continue
        return out

    def _excluded_one(self, rel: str) -> bool:
        ign = Ignore(self.root)
        partes = rel.split("/")
        if any(p in DEFAULT_EXCLUDE_DIRS and not ign.forces("/".join(partes[:k + 1])) for k, p in enumerate(partes[:-1])):
            return True
        return any(ign.ignored("/".join(partes[:k + 1]), k < len(partes) - 1) for k in range(len(partes)))

    # ── actualización ─────────────────────────────────────────────────────────────────────────
    def update(self, paths: list[str] | None = None) -> dict:
        """Completa (paths=None) o por evento de archivo (paths relativos). Devuelve contadores."""
        t0 = time.perf_counter()
        db = self.db
        existentes = {r["path"]: (r["size"], r["mtime_ns"], r["sha"], r["status"])
                      for r in db.execute("SELECT path,size,mtime_ns,sha,status FROM files")}
        if paths is None:
            escaneo = self._scan()
            candidatos = sorted(escaneo)
            borrados = sorted(set(existentes) - set(escaneo))
        else:
            candidatos, borrados, escaneo = [], [], {}
            for p in sorted({x.replace("\\", "/").lstrip("./") if x.startswith("./") else x.replace("\\", "/") for x in paths}):
                f = self.root / p
                if os.path.splitext(p)[1].lower() not in LANG_BY_EXT or self._excluded_one(p):
                    if p in existentes:
                        borrados.append(p)
                    continue
                try:
                    st = f.stat()
                except OSError:
                    if p in existentes:
                        borrados.append(p)
                    continue
                if f.is_file() and not f.is_symlink():
                    escaneo[p] = (st.st_size, st.st_mtime_ns)
                    candidatos.append(p)
        st_cnt = {"added": 0, "changed": 0, "removed": len(borrados), "unchanged": 0, "unparsed": 0, "skipped": 0}
        cambiados: set[str] = set()
        nombres: set[str] = set()
        estructura = bool(borrados)
        for p in borrados:
            nombres |= {r[0] for r in db.execute("SELECT name FROM symbols WHERE path=?", (p,))}
            self._drop(p)
            cambiados.add(p)
        for p in candidatos:
            size, mt = escaneo[p]
            ex = existentes.get(p)
            if ex and ex[0] == size and ex[1] == mt:
                st_cnt["unchanged"] += 1
                continue
            try:
                data = (self.root / p).read_bytes()
            except OSError:
                continue
            sha = hashlib.sha256(data).hexdigest()
            if ex and ex[2] == sha:
                db.execute("UPDATE files SET mtime_ns=?, size=? WHERE path=?", (mt, size, p))
                st_cnt["unchanged"] += 1
                continue
            antes = {r[0] for r in db.execute("SELECT name FROM symbols WHERE path=?", (p,))}
            self._drop(p)
            nuevo = self._index_file(p, data, sha, size, mt)
            st_cnt["changed" if ex else "added"] += 1
            if not ex:
                estructura = True
            st_cnt["unparsed" if nuevo[0] == "unparsed" else "skipped" if nuevo[0] == "skipped" else "unchanged"] += \
                0 if nuevo[0] == "ok" else 1
            nombres |= antes | nuevo[1]
            cambiados.add(p)
        if cambiados:
            self._resolve(cambiados, nombres, todo_imports=estructura, completo=not existentes)
        db.commit()
        st_cnt["seconds"] = round(time.perf_counter() - t0, 4)
        return st_cnt

    def _drop(self, p: str) -> None:
        for t in ("files", "symbols", "refs", "imports"):
            self.db.execute(f"DELETE FROM {t} WHERE path=?", (p,))          # noqa: S608  # nosec B608 — tabla interna

    def _index_file(self, p: str, data: bytes, sha: str, size: int, mt: int) -> tuple[str, set[str]]:
        db = self.db
        lang = LANG_BY_EXT[os.path.splitext(p)[1].lower()]

        def reg(status: str, reason: str = "", nl: int = 0) -> tuple[str, set]:
            db.execute("INSERT INTO files(path,sha,lang,size,mtime_ns,status,reason,nlines) VALUES(?,?,?,?,?,?,?,?)",
                       (p, sha, lang, size, mt, status, reason, nl))
            return status, set()
        if size > MAX_FILE_BYTES:
            return reg("skipped", f"demasiado grande (>{MAX_FILE_BYTES} bytes)")
        if _SKIP_NAME.search(p):
            return reg("skipped", "minificado/empaquetado/generado por nombre")
        try:
            texto = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                texto = data.decode("latin-1") if b"\x00" not in data else None
            except Exception:                              # noqa: BLE001
                texto = None
            if texto is None:
                return reg("unparsed", "binario o codificación no legible")
        cab = "\n".join(texto.split("\n", 4)[:4])
        if _GEN_HEAD.search(cab):
            return reg("skipped", "cabecera de archivo generado")
        nl = texto.count("\n") + 1
        try:
            parsed = PARSERS[lang](texto, p)
        except Exception as exc:                           # noqa: BLE001  — un extractor que falla no tumba el índice
            return reg("unparsed", f"fallo del extractor: {type(exc).__name__}: {str(exc)[:80]}", nl)
        if parsed.error:
            return reg("unparsed", parsed.error, nl)
        db.execute("INSERT INTO files(path,sha,lang,size,mtime_ns,status,reason,nlines) VALUES(?,?,?,?,?,'ok','',?)",
                   (p, sha, parsed.lang, size, mt, nl))
        db.executemany("INSERT INTO symbols VALUES(?,?,?,?,?,?,?,?)",
                       [(p, s.name, s.qual, s.kind, s.line, s.end, s.sig, s.parent) for s in parsed.syms])
        db.executemany("INSERT INTO refs VALUES(?,?,?,?,?,?,NULL,NULL,NULL)",
                       [(p, r.line, r.name, r.kind, r.encl, r.recv) for r in parsed.refs])
        db.executemany("INSERT INTO imports VALUES(?,?,?,?,?,NULL)", [(p, i.line, i.module, i.name, i.alias) for i in parsed.imps])
        return "ok", {s.name for s in parsed.syms}

    # ── resolución ────────────────────────────────────────────────────────────────────────────
    def _context(self) -> dict:
        db = self.db
        files = {r["path"]: r["lang"] for r in db.execute("SELECT path,lang FROM files WHERE status='ok'")}
        fileset = set(files)
        defs: dict[str, list] = defaultdict(list)
        top: dict[str, dict[str, str]] = defaultdict(dict)
        quals: set[tuple[str, str]] = set()
        kinds: dict[tuple[str, str], str] = {}
        for r in db.execute("SELECT path,name,qual,kind,parent FROM symbols ORDER BY path,line,qual"):
            defs[r["name"]].append((r["path"], r["qual"], r["kind"], r["parent"]))
            quals.add((r["path"], r["qual"]))
            kinds[(r["path"], r["qual"])] = r["kind"]
            if not r["parent"]:
                top[r["path"]].setdefault(r["name"], r["qual"])
        # nombres de módulo Python
        modidx: dict[str, set[str]] = defaultdict(set)
        rootpkg = self.root.name if (self.root / "__init__.py").exists() else ""
        for p, lang in files.items():
            if lang != "python":
                continue
            partes = p.split("/")
            stem = partes[-1][:-3]
            dirs = partes[:-1]
            pk = []
            for k in range(len(dirs), 0, -1):
                if "/".join(dirs[:k] + ["__init__.py"]) in fileset:
                    pk.insert(0, dirs[k - 1])
                else:
                    break
            if len(pk) == len(dirs) and rootpkg:
                pk.insert(0, rootpkg)
            nombre = pk + ([] if stem == "__init__" else [stem])
            if nombre:
                modidx[".".join(nombre)].add(p)
            elif stem == "__init__":
                modidx[""].add(p)
        return {"files": files, "fileset": fileset, "defs": defs, "top": top, "quals": quals, "kinds": kinds, "modidx": modidx,
                "rootpkg": rootpkg}

    @staticmethod
    def _mod_to_file(ctx: dict, path: str, lang: str, module: str) -> str | None:
        if lang == "python":
            if module.startswith("."):
                n = len(module) - len(module.lstrip("."))
                base = posixpath.dirname(path)
                for _ in range(n - 1):
                    base = posixpath.dirname(base)
                resto = module.lstrip(".").replace(".", "/")
                cand = [posixpath.join(base, resto + ".py"), posixpath.join(base, resto, "__init__.py")] if resto else \
                    [posixpath.join(base, "__init__.py")]
                for c in cand:
                    c = posixpath.normpath(c)
                    if c in ctx["fileset"]:
                        return c
                return None
            hit = ctx["modidx"].get(module)
            return next(iter(hit)) if hit and len(hit) == 1 else None
        if not module.startswith("."):
            return None
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), module))
        cand = [base] + [base + e for e in JS_EXTS] + [posixpath.join(base, "index" + e) for e in JS_EXTS]
        for c in cand:
            if c in ctx["fileset"]:
                return c
        return None

    def _resolve(self, cambiados: set[str], nombres: set[str], *, todo_imports: bool, completo: bool) -> None:
        db = self.db
        ctx = self._context()
        # imports: resolver rpath
        filtro = "" if todo_imports or completo else f" WHERE path IN ({','.join('?' * len(cambiados))})"
        args = [] if todo_imports or completo else sorted(cambiados)
        imps = db.execute(f"SELECT rowid AS id,path,module,name,alias FROM imports{filtro}", args).fetchall()   # noqa: S608  # nosec B608
        for r in imps:
            lang = ctx["files"].get(r["path"])
            rp = self._mod_to_file(ctx, r["path"], lang, r["module"]) if lang else None
            db.execute("UPDATE imports SET rpath=? WHERE rowid=?", (rp, r["id"]))
        # bindings por archivo
        bind: dict[str, dict[str, tuple]] = defaultdict(dict)
        for r in db.execute("SELECT path,module,name,alias,rpath FROM imports ORDER BY path,line,rowid"):
            lang = ctx["files"].get(r["path"])
            if lang is None:
                continue
            if r["name"] == "":
                local = r["alias"] or r["module"].split(".")[0]
                rp = r["rpath"] if r["alias"] or "." not in r["module"] else self._mod_to_file(ctx, r["path"], lang, local)
                bind[r["path"]][local] = ("mod", rp, "")
            elif r["name"] == "*":
                bind[r["path"]][r["alias"]] = ("mod", r["rpath"], "")
            else:
                local = r["alias"] or r["name"]
                bind[r["path"]][local] = ("name", r["rpath"], r["name"], r["module"])
        # refs afectadas
        sel = db.execute("SELECT rowid AS id,path,name,kind,encl,recv FROM refs").fetchall() if completo else None
        if sel is None:
            ids: dict[int, sqlite3.Row] = {}
            ch = sorted(cambiados)
            for i in range(0, len(ch), 500):
                parte = ch[i:i + 500]
                for r in db.execute(f"SELECT rowid AS id,path,name,kind,encl,recv FROM refs WHERE path IN ({','.join('?' * len(parte))})", parte):   # noqa: S608  # nosec B608
                    ids[r["id"]] = r
            nm = sorted(nombres)
            for i in range(0, len(nm), 500):
                parte = nm[i:i + 500]
                for r in db.execute(f"SELECT rowid AS id,path,name,kind,encl,recv FROM refs WHERE name IN ({','.join('?' * len(parte))})", parte):   # noqa: S608  # nosec B608
                    ids[r["id"]] = r
            sel = list(ids.values())
        upd = []
        for r in sel:
            tp, tq, cf = self._resolve_ref(ctx, bind, r)
            upd.append((tp, tq, cf, r["id"]))
        db.executemany("UPDATE refs SET tpath=?, tqual=?, conf=? WHERE rowid=?", upd)

    def _resolve_ref(self, ctx: dict, bind: dict, r) -> tuple:
        path, name, recv, encl = r["path"], r["name"], r["recv"], r["encl"]
        top, quals, defs, kinds = ctx["top"], ctx["quals"], ctx["defs"], ctx["kinds"]
        b = bind.get(path, {})
        if recv == "":
            if name in top.get(path, {}):
                return path, top[path][name], CONF_EXTRAIDA
            if name in b:
                return self._from_binding(ctx, b[name], name)
            cand = [d for d in defs.get(name, []) if not d[3]]
            return self._by_candidates(cand)
        raiz = recv.split(".")[0]
        if recv in ("self", "cls", "this", "super"):
            partes = encl.split(".") if encl else []
            for k in range(len(partes), 0, -1):
                cls = ".".join(partes[:k])
                if kinds.get((path, cls)) == "class" and (path, f"{cls}.{name}") in quals:
                    return path, f"{cls}.{name}", CONF_EXTRAIDA
        elif "." not in recv:
            if (path, f"{recv}.{name}") in quals and kinds.get((path, recv)) == "class":
                return path, f"{recv}.{name}", CONF_EXTRAIDA
            bd = b.get(raiz)
            if bd:
                if bd[0] == "mod" and bd[1]:
                    q = top.get(bd[1], {}).get(name)
                    return (bd[1], q, CONF_EXTRAIDA) if q else (bd[1], None, CONF_INFERIDA)
                if bd[0] == "name" and bd[1]:
                    if (bd[1], f"{bd[2]}.{name}") in quals:
                        return bd[1], f"{bd[2]}.{name}", CONF_EXTRAIDA
                    sub = self._mod_to_file(ctx, path, ctx["files"].get(path), bd[3] + ("." if not bd[3].endswith(".") else "") + bd[2])
                    if sub and name in top.get(sub, {}):
                        return sub, top[sub][name], CONF_EXTRAIDA
                if bd[1] is None:
                    return None, None, CONF_SIN              # módulo externo (os, json, react…)
        elif raiz in b and b[raiz][0] in ("mod", "name") and b[raiz][1] is None:
            return None, None, CONF_SIN
        cand = [d for d in defs.get(name, []) if d[2] in ("method", "function", "class")]
        return self._by_candidates(cand)

    @staticmethod
    def _by_candidates(cand: list) -> tuple:
        if not cand:
            return None, None, CONF_SIN
        if len(cand) == 1:
            return cand[0][0], cand[0][1], CONF_INFERIDA
        return None, None, CONF_AMBIGUA

    def _from_binding(self, ctx: dict, bd: tuple, name: str) -> tuple:
        if bd[0] == "mod":
            return (bd[1], None, CONF_EXTRAIDA) if bd[1] else (None, None, CONF_SIN)
        _, f, orig, module = bd
        if f is None:
            return None, None, CONF_SIN
        q = ctx["top"].get(f, {}).get(orig)
        if q:
            return f, q, CONF_EXTRAIDA
        sub = self._mod_to_file(ctx, "", ctx["files"].get(f), module + ("." if not module.endswith(".") else "") + orig) \
            if ctx["files"].get(f) == "python" and not module.startswith(".") else None
        if sub:
            return sub, None, CONF_EXTRAIDA                       # `from pkg import submodulo`
        return f, None, CONF_INFERIDA                              # reexportado/default: se sabe el archivo, no el símbolo

    # ── consultas (solo lectura) ──────────────────────────────────────────────────────────────
    def stats(self) -> dict:
        db = self.db
        q = lambda s: db.execute(s).fetchone()[0]      # noqa: E731
        return {"files": q("SELECT COUNT(*) FROM files"), "ok": q("SELECT COUNT(*) FROM files WHERE status='ok'"),
                "unparsed": q("SELECT COUNT(*) FROM files WHERE status='unparsed'"),
                "skipped": q("SELECT COUNT(*) FROM files WHERE status='skipped'"), "symbols": q("SELECT COUNT(*) FROM symbols"),
                "refs": q("SELECT COUNT(*) FROM refs"), "imports": q("SELECT COUNT(*) FROM imports")}

    def find_symbols(self, name: str, kind: str | None = None, k: int = 30, path: str = "") -> list[dict]:
        n = name.strip()
        if not n:
            return []
        low = n.lower()
        filas = self.db.execute(
            "SELECT path,name,qual,kind,line,end_line,sig FROM symbols WHERE (lower(name)=? OR lower(qual)=? OR lower(name) LIKE ? ESCAPE '\\') "
            "AND (?='' OR path LIKE ?) ORDER BY path,line", (low, low, "%" + low.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%",
                                                              path, path.rstrip("/") + "%")).fetchall()
        res = []
        for r in filas:
            if kind and r["kind"] != kind:
                continue
            exacto = r["name"].lower() == low or r["qual"].lower() == low
            res.append({"path": r["path"], "line": r["line"], "end": r["end_line"], "kind": r["kind"], "qual": r["qual"],
                        "sig": r["sig"], "exact": exacto})
        res.sort(key=lambda d: (not d["exact"], d["path"], d["line"]))
        return res[:k]

    @staticmethod
    def needs_text_escalation(res: list[dict], name: str) -> bool:
        """W3/IX-04: el índice devolvió símbolos pero ninguno ES el nombre buscado (solo lo contienen como subcadena, p. ej. caso X08:
        `maxContentLength` es una clave de configuración y salen `hasMaxContentLength`/`enforceMaxContentLength`). Entonces la respuesta
        estructural no basta: hay que mirar el texto."""
        low = name.strip().lower()
        if not res or not low:
            return False
        return not any(r.get("exact") or r["qual"].lower() == low or r["qual"].lower().endswith("." + low) for r in res)

    def grep_word(self, word: str, k: int = 12, per_file: int = 2) -> list[dict]:
        """Búsqueda de texto exacta (palabra completa, distingue mayúsculas) sobre los archivos que conoce el índice (respeta sus exclusiones).
        Archivos ordenados por nº de coincidencias; devuelve ≤k líneas {path,line,text}."""
        w = word.strip()
        if not w:
            return []
        rx = re.compile(r"(?<![\w$])" + re.escape(w) + r"(?![\w$])")
        hall: list[tuple[int, str, list]] = []
        for (p,) in self.db.execute("SELECT path FROM files ORDER BY path").fetchall():
            try:
                txt = (self.root / p).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if w not in txt:
                continue
            ls = [(i, ln) for i, ln in enumerate(txt.splitlines(), 1) if rx.search(ln)]
            if ls:
                hall.append((len(ls), p, ls))
        hall.sort(key=lambda t: (-t[0], t[1]))
        out: list[dict] = []
        for _n, p, ls in hall:
            for i, ln in ls[:per_file]:
                if len(out) < k:
                    out.append({"path": p, "line": i, "text": " ".join(ln.split())[:140]})
        return out

    def references(self, name: str, path: str = "", kinds=("call", "ref"), k: int = 60) -> list[dict]:
        simple = name.rsplit(".", 1)[-1]
        filas = self.db.execute("SELECT path,line,name,kind,encl,recv,tpath,tqual,conf FROM refs WHERE name=? AND (?='' OR path LIKE ?) "
                                "ORDER BY path,line", (simple, path, path.rstrip("/") + "%")).fetchall()
        res = []
        for r in filas:
            if r["kind"] not in kinds:
                continue
            if "." in name and r["tqual"] and r["tqual"] != name and r["conf"] in (CONF_EXTRAIDA, CONF_INFERIDA):
                continue
            res.append({"path": r["path"], "line": r["line"], "kind": r["kind"], "in": r["encl"], "recv": r["recv"],
                        "target": f"{r['tpath']}::{r['tqual']}" if r["tpath"] else None, "conf": r["conf"]})
        return res[:k]

    def callers(self, name: str, k: int = 60) -> list[dict]:
        return self.references(name, kinds=("call",), k=k)

    def file_schema(self, path: str) -> dict | None:
        f = self.db.execute("SELECT path,lang,status,reason,nlines FROM files WHERE path=?", (path,)).fetchone()
        if not f:
            return None
        syms = [dict(r) for r in self.db.execute("SELECT qual,kind,line,end_line,sig FROM symbols WHERE path=? ORDER BY line,qual", (path,))]
        imps = [dict(r) for r in self.db.execute("SELECT line,module,name,alias,rpath FROM imports WHERE path=? ORDER BY line,rowid", (path,))]
        return {**dict(f), "symbols": syms, "imports": imps}

    def unparsed(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT path,status,reason FROM files WHERE status IN ('unparsed','skipped') ORDER BY status,path")]

    def dump(self) -> dict:
        """Estado canónico (sin mtime) para comprobar que un índice reconstruido desde cero es idéntico."""
        d = self.db
        return {
            "files": [tuple(r) for r in d.execute("SELECT path,sha,lang,size,status,reason,nlines FROM files ORDER BY path")],
            "symbols": [tuple(r) for r in d.execute("SELECT * FROM symbols ORDER BY path,line,qual,kind,name")],
            "refs": [tuple(r) for r in d.execute("SELECT * FROM refs ORDER BY path,line,name,kind,recv,encl,conf,tpath,tqual")],
            "imports": [tuple(r) for r in d.execute("SELECT * FROM imports ORDER BY path,line,module,name,alias,rpath")]}

    def verify(self, path: str, line: int, needle: str) -> bool:
        """Comprueba contra el archivo REAL que `path:line` contiene `needle` (nombre simple)."""
        try:
            ls = (self.root / path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return False
        return 1 <= line <= len(ls) and needle.rsplit(".", 1)[-1] in ls[line - 1]


def doctor_checks(idx: CodeIndex) -> list[dict]:
    """Comprobaciones para `doctor` (formato de core/doctor._chk): archivos que no se pudieron analizar o se omitieron."""
    malos = [u for u in idx.unparsed() if u["status"] == "unparsed"]
    omit = [u for u in idx.unparsed() if u["status"] == "skipped"]
    out = [{"id": "code_index.unparsed", "status": "warn" if malos else "ok",
            "msg": (f"{len(malos)} archivo(s) de código no se pudieron analizar" if malos else "todos los archivos de código se analizaron"),
            "files": malos[:50]},
           {"id": "code_index.skipped", "status": "ok", "msg": f"{len(omit)} archivo(s) omitidos (generados/minificados/grandes)",
            "files": omit[:50]}]
    return out
