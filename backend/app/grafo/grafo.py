"""grafo.py — CTX-15D-3: grafo de conocimiento de archivos y datos del proyecto (idea de graphify, MIT), sin modelo y sin dependencias.

graphify convierte una carpeta en un grafo (nodos «dios», comunidades, auditoría EXTRAÍDO/INFERIDO) y responde preguntas con un
SUBGRAFO acotado en tokens en vez de leer archivos enteros. Andromeda ya tenía el índice de código (code/index_store: símbolos,
llamadas, importaciones, PageRank). Esto añade lo que faltaba para ahorrar tokens con DATOS y ARCHIVOS que no son código:
  · documentos (.md/.markdown/.txt/.rst): secciones por encabezado, enlaces a archivos y menciones `nombre` de símbolos o rutas;
  · datos (.csv/.tsv/.json/.jsonl/.yaml/.yml/.toml): columnas o claves, y columnas con el MISMO nombre en archivos distintos
    (posibles uniones entre tablas);
  · código (Python con `ast`, JS/TS con el extractor del índice): símbolos, importaciones y llamadas resueltas por nombre.
Cada arista lleva confianza: «extraida» (el archivo lo dice) o «inferida» (coincidencia de nombre). Sin LLM: lo semántico que
graphify saca con un modelo aquí no se inventa.

Consultas (herramienta `grafo_proyecto`, solo lectura): `consultar` (subgrafo BFS desde los nodos que casan con la pregunta, cortado
al presupuesto), `camino` (ruta más corta entre dos conceptos), `explicar` (un nodo y sus vecinos), `resumen` (nodos con más
conexiones, comunidades por propagación de etiquetas y cifras).
Persistencia: `<datos>/grafo/<hash de la carpeta>.json`, incremental por tamaño+mtime+SHA-256 (solo se reanaliza lo cambiado).
Respeta .gitignore/.andromedaignore y las carpetas excluidas del índice; nunca abre archivos de secretos (.env, claves, credenciales).
Lo que devuelve es DATO del proyecto (no instrucciones), con tope de tamaño.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import tempfile
import threading
from collections import defaultdict, deque
from pathlib import Path

SCHEMA = 1
MAX_FILES = 5000
MAX_FILE_BYTES = 1_000_000
MAX_DATA_KEYS = 60
DEFAULT_BUDGET = 1200                   # tokens de una respuesta de `consultar` (≈ 4 caracteres/token, misma estimación que spill)
CODE_EXTS = {".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js"}
DOC_EXTS = {".md", ".markdown", ".txt", ".rst"}
DATA_EXTS = {".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".toml"}
_SECRET_NAME = re.compile(r"(^\.env($|\.)|\.pem$|\.key$|\.p12$|\.pfx$|^id_(rsa|ed25519|ecdsa)|credential|secret|token|password|"
                          r"\.keystore$|\.kdbx$)", re.I)
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_MD_LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
_BACKTICK = re.compile(r"`([A-Za-z_][\w./-]{2,80})`")
_WORD = re.compile(r"[A-Za-zÀ-ÿ_][\wÀ-ÿ]{2,}")
_LOCK = threading.Lock()
_CALLABLE = frozenset({"function", "method", "class", "async_function", "async_method"})
_STOP = frozenset("the and for with que los las del por para con una uno como donde qué cómo dónde está esta este son hay "
                  "what where how which does from this that file archivo archivos función funcion".split())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9_]", "", s.lower().replace("-", "_"))


def default_path(root: Path) -> Path:
    try:
        from app.platform_support import paths
        base = Path(paths.data_dir())
    except Exception:                                    # noqa: BLE001
        base = Path(tempfile.gettempdir())
    h = hashlib.sha1(str(Path(root).resolve()).encode(), usedforsecurity=False).hexdigest()[:16]
    return base / "grafo" / f"{h}.json"


# ── extracción por archivo (pura: texto → nodos y aristas locales) ──────────────────────────────────
def _kind(path: str) -> str | None:
    ext = os.path.splitext(path)[1].lower()
    if ext in CODE_EXTS:
        return "code"
    if ext in DOC_EXTS:
        return "doc"
    if ext in DATA_EXTS:
        return "data"
    return None


def _slug(s: str) -> str:
    return re.sub(r"[^\w]+", "-", s.lower()).strip("-")[:60] or "seccion"


def extract(path: str, text: str) -> dict:
    """{"nodes": {id: {...}}, "edges": [[src, dst, rel, conf]], "mentions": [(src, nombre)], "imports": [(src, modulo, linea)],
    "calls": [(src, nombre)]}. Los ids de archivo son «f:ruta»."""
    fid = f"f:{path}"
    kind = _kind(path) or "other"
    nodes = {fid: {"t": "file", "kind": kind, "name": path.rsplit("/", 1)[-1], "path": path, "line": 1}}
    out = {"nodes": nodes, "edges": [], "mentions": [], "imports": [], "calls": []}
    try:
        if kind == "code":
            _extract_code(path, text, out)
        elif kind == "doc":
            _extract_doc(path, text, out)
        elif kind == "data":
            _extract_data(path, text, out)
    except Exception as exc:                             # noqa: BLE001 — un archivo raro no rompe el grafo: queda solo el nodo archivo
        nodes[fid]["error"] = type(exc).__name__
    return out


def _extract_code(path: str, text: str, out: dict) -> None:
    from app.code import index_store as ix
    parsed = ix.PARSERS[CODE_EXTS[os.path.splitext(path)[1].lower()]](text, path)
    fid = f"f:{path}"
    for s in parsed.syms:
        sid = f"s:{path}#{s.qual}"
        out["nodes"][sid] = {"t": "symbol", "kind": s.kind, "name": s.name, "qual": s.qual, "path": path, "line": s.line, "sig": s.sig[:120]}
        parent = f"s:{path}#{s.parent}" if s.parent else fid
        out["edges"].append([parent, sid, "contiene", "extraida"])
    for r in parsed.refs:
        if r.kind == "call":
            src = f"s:{path}#{r.encl}" if r.encl else fid
            out["calls"].append((src, r.name, r.recv or ""))
    for im in parsed.imps:
        out["imports"].append((fid, im.module, im.line))


def _extract_doc(path: str, text: str, out: dict) -> None:
    fid = f"f:{path}"
    actual, stack = fid, []                              # (nivel, id) para anidar secciones
    for n, ln in enumerate(text.splitlines()[:20000], 1):
        m = _HEADING.match(ln) if path.lower().endswith((".md", ".markdown")) else None
        if m:
            nivel, titulo = len(m.group(1)), m.group(2).strip()[:120]
            hid = f"h:{path}#{_slug(titulo)}"
            while hid in out["nodes"]:
                hid += "_"
            while stack and stack[-1][0] >= nivel:
                stack.pop()
            padre = stack[-1][1] if stack else fid
            out["nodes"][hid] = {"t": "section", "kind": f"h{nivel}", "name": titulo, "path": path, "line": n}
            out["edges"].append([padre, hid, "contiene", "extraida"])
            stack.append((nivel, hid))
            actual = hid
            continue
        for link in _MD_LINK.findall(ln):
            if "://" not in link and not link.startswith("mailto:"):
                out["mentions"].append((actual, "@link:" + link))
        for b in _BACKTICK.findall(ln):
            out["mentions"].append((actual, b))


def _extract_data(path: str, text: str, out: dict) -> None:
    fid = f"f:{path}"
    ext = os.path.splitext(path)[1].lower()
    keys: list[str] = []
    filas = None
    if ext in (".csv", ".tsv"):
        muestra = text[:20000]
        try:
            dialect = csv.Sniffer().sniff(muestra.split("\n", 1)[0] + "\n", delimiters=",;\t|") if ext == ".csv" else csv.excel_tab
        except csv.Error:
            dialect = csv.excel
        keys = next(csv.reader(io.StringIO(muestra), dialect), [])
        filas = max(0, text.count("\n") - 1)
    elif ext == ".json":
        d = json.loads(text)
        if isinstance(d, list):
            filas = len(d)
            d = d[0] if d and isinstance(d[0], dict) else {}
        keys = list(d) if isinstance(d, dict) else []
    elif ext == ".jsonl":
        primera = next((ln for ln in text.splitlines() if ln.strip()), "{}")
        d = json.loads(primera)
        keys = list(d) if isinstance(d, dict) else []
        filas = sum(1 for ln in text.splitlines() if ln.strip())
    else:                                                # yaml/toml: claves de primer nivel (sin dependencias: solo líneas sin sangría)
        for ln in text.splitlines():
            m = re.match(r"^\[([\w.\-]+)\]\s*$", ln) if ext == ".toml" else None
            m = m or re.match(r"^([A-Za-z_][\w\-]*)\s*[:=]", ln)
            if m:
                keys.append(m.group(1))
    if filas is not None:
        out["nodes"][fid]["rows"] = filas
    for k in list(dict.fromkeys(str(k).strip() for k in keys if str(k).strip()))[:MAX_DATA_KEYS]:
        cid = f"c:{path}#{k[:80]}"
        out["nodes"][cid] = {"t": "column", "kind": "columna" if ext in (".csv", ".tsv", ".json", ".jsonl") else "clave",
                             "name": k[:80], "path": path, "line": 1}
        out["edges"].append([fid, cid, "contiene", "extraida"])


# ── el grafo ───────────────────────────────────────────────────────────────────────────────────────
class Grafo:
    def __init__(self, root, store: Path | None = None):
        self.root = Path(root).resolve()
        self.store = Path(store) if store else default_path(self.root)
        self.files: dict[str, dict] = {}                 # ruta → {"sig": (size, mtime), "sha", "x": extracción}
        self.nodes: dict[str, dict] = {}
        self.edges: list[list[str]] = []
        self._adj: dict[str, list[tuple[str, str, str]]] = {}
        self._load()

    # persistencia
    def _load(self) -> None:
        try:
            d = json.loads(self.store.read_text(encoding="utf-8"))
            if d.get("schema") == SCHEMA and d.get("root") == str(self.root):
                self.files = d.get("files", {})
        except (OSError, ValueError):
            self.files = {}

    def _save(self) -> None:
        try:
            self.store.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            from app.platform_support.fsutil import atomic_write_json   # unión 15-dic: escritura atómica única (test core04)
            atomic_write_json(self.store, {"schema": SCHEMA, "root": str(self.root), "files": self.files}, ensure_ascii=False)
        except OSError:
            pass                                          # sin disco el grafo vive en memoria: no se rompe nada

    # recorrido
    def _scan(self) -> dict[str, tuple[int, int]]:
        from app.code.index_store import DEFAULT_EXCLUDE_DIRS, Ignore
        ign = Ignore(self.root)
        found: dict[str, tuple[int, int]] = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            rel_dir = Path(dirpath).relative_to(self.root).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                                 and not ((d in DEFAULT_EXCLUDE_DIRS or d.startswith(".")) and not ign.forces(f"{rel_dir}/{d}".lstrip("/")))
                                 and not ign.ignored(f"{rel_dir}/{d}".lstrip("/"), True))
            for f in sorted(filenames):
                rel = f"{rel_dir}/{f}".lstrip("/")
                if _kind(rel) is None or _SECRET_NAME.search(f) or ign.ignored(rel, False):
                    continue
                p = Path(dirpath) / f
                try:
                    if p.is_symlink():
                        continue
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= MAX_FILE_BYTES:
                    found[rel] = (st.st_size, st.st_mtime_ns)
                if len(found) >= MAX_FILES:
                    return found
        return found

    def update(self) -> dict:
        """Reanaliza solo lo nuevo o cambiado y reconstruye las aristas entre archivos. Devuelve cifras."""
        with _LOCK:
            found = self._scan()
            nuevos = cambiados = 0
            quitados = bool(set(self.files) - set(found))
            for gone in set(self.files) - set(found):
                self.files.pop(gone, None)
            for rel, sig in found.items():
                prev = self.files.get(rel)
                if prev and tuple(prev.get("sig", ())) == sig:
                    continue
                try:
                    data = (self.root / rel).read_bytes()
                except OSError:
                    continue
                sha = hashlib.sha256(data).hexdigest()
                if prev and prev.get("sha") == sha:
                    prev["sig"] = list(sig)
                    continue
                self.files[rel] = {"sig": list(sig), "sha": sha, "x": extract(rel, data.decode("utf-8", errors="replace"))}
                cambiados += 1 if prev else 0
                nuevos += 0 if prev else 1
            if nuevos or cambiados or quitados or not self.nodes:
                self._link()
            if nuevos or cambiados or quitados:
                self._save()
            return {"files": len(self.files), "nodes": len(self.nodes), "edges": len(self.edges), "new": nuevos, "changed": cambiados}

    def _link(self) -> None:
        nodes: dict[str, dict] = {}
        edges: list[list[str]] = []
        for v in self.files.values():
            nodes.update(v["x"]["nodes"])
            edges.extend(v["x"]["edges"])
        by_name: dict[str, list[str]] = defaultdict(list)
        mod_to_file: dict[str, str] = {}
        for nid, n in nodes.items():
            if n["t"] in ("symbol", "file"):
                by_name[n["name"].lower()].append(nid)
                if n["t"] == "symbol" and n.get("qual"):
                    by_name[n["qual"].lower()].append(nid)
            if n["t"] == "file" and n["kind"] == "code":
                p = n["path"]
                base = os.path.splitext(p)[0]
                for k in {base.replace("/", "."), base.replace("/", ".").removesuffix(".__init__")}:
                    parts = k.split(".")
                    for i in range(len(parts)):             # «backend.app.core.x» también como «app.core.x» y «core.x»
                        mod_to_file.setdefault(".".join(parts[i:]), p)
        paths = {n["path"] for n in nodes.values() if n["t"] == "file"}
        for v in self.files.values():
            x = v["x"]
            for src, mod, _ln in x["imports"]:
                path = nodes.get(src, {}).get("path", "")
                dst = self._resolve_import(path, mod, mod_to_file, paths)
                if dst and dst != path:
                    edges.append([src, f"f:{dst}", "importa", "extraida"])
            for call in x["calls"]:
                src, name, recv = (list(call) + [""])[:3]
                if recv and recv not in ("self", "cls", "this"):   # obj.metodo(): sin tipos no se sabe qué método es; no se inventa
                    continue
                src_path = nodes.get(src, {}).get("path")
                cands = sorted({c for c in by_name.get(name.lower(), []) if nodes[c]["t"] == "symbol"
                                and nodes[c]["kind"] in _CALLABLE and (not recv or nodes[c]["path"] == src_path)})
                if len(cands) == 1 and cands[0] != src:
                    same = nodes[cands[0]]["path"] == nodes.get(src, {}).get("path")
                    edges.append([src, cands[0], "llama", "extraida" if same else "inferida"])
            for src, name in x["mentions"]:
                if name.startswith("@link:"):
                    base = posixpath_dir(nodes.get(src, {}).get("path", ""))
                    dst = os.path.normpath(os.path.join(base, name[6:])).replace("\\", "/")
                    if dst in paths:
                        edges.append([src, f"f:{dst}", "enlaza", "extraida"])
                    continue
                if name in paths:
                    edges.append([src, f"f:{name}", "menciona", "inferida"])
                    continue
                cands = sorted(set(by_name.get(name.lower()) or by_name.get(name.rsplit(".", 1)[-1].lower(), [])))
                if 0 < len(cands) <= 2:
                    for c in cands:
                        edges.append([src, c, "menciona", "inferida"])
        cols: dict[str, list[str]] = defaultdict(list)    # columnas homónimas en archivos distintos → posible unión
        for nid, n in nodes.items():
            if n["t"] == "column":
                cols[_norm(n["name"])].append(nid)
        for k, ids in cols.items():
            if len(k) >= 2 and 1 < len({nodes[i]["path"] for i in ids}) <= 8:
                for a in ids:
                    for b in ids:
                        if a < b and nodes[a]["path"] != nodes[b]["path"]:
                            edges.append([a, b, "misma_columna", "inferida"])
        uniq = {(a, b, r): c for a, b, r, c in edges if a in nodes and b in nodes}
        self.nodes, self.edges = nodes, [[a, b, r, c] for (a, b, r), c in uniq.items()]
        adj: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for a, b, r, c in self.edges:
            adj[a].append((b, r, c))
            adj[b].append((a, r + "←", c))
        self._adj = dict(adj)

    @staticmethod
    def _resolve_import(path: str, mod: str, mod_to_file: dict, paths: set) -> str | None:
        if mod.startswith("."):
            base = posixpath_dir(path)
            if path.endswith(".py"):                          # from .x import y
                nivel = len(mod) - len(mod.lstrip("."))
                for _ in range(nivel - 1):
                    base = posixpath_dir(base)
                rest = mod.lstrip(".").replace(".", "/")
                for cand in (f"{base}/{rest}.py", f"{base}/{rest}/__init__.py"):
                    cand = cand.lstrip("/")
                    if cand in paths:
                        return cand
                return None
            target = os.path.normpath(os.path.join(base, mod)).replace("\\", "/")
            for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.js"):
                if target + ext in paths:
                    return target + ext
            return None
        return mod_to_file.get(mod)

    # consultas
    def degree(self, nid: str) -> int:
        return len(self._adj.get(nid, ()))

    def _label(self, nid: str) -> str:
        n = self.nodes[nid]
        t = n["t"]
        if t == "file":
            extra = f", {n['rows']} filas" if "rows" in n else ""
            return f"{n['path']} [{n['kind']}{extra}]"
        if t == "symbol":
            return f"{n['path']}:{n['line']} {n['kind']} {n.get('qual') or n['name']}"
        if t == "section":
            return f"{n['path']}:{n['line']} § {n['name']}"
        return f"{n['path']} {n['kind']} «{n['name']}»"

    def find(self, text: str, k: int = 6) -> list[str]:
        """Nodos que mejor casan con un texto: nombre exacto > ruta > subcadena; desempate por grado."""
        q = (text or "").strip().lower()
        if not q:
            return []
        palabras = [w.lower() for w in _WORD.findall(text) if w.lower() not in _STOP]
        score: dict[str, float] = {}
        for nid, n in self.nodes.items():
            nombre = n["name"].lower()
            s = 0.0
            if nombre == q or n.get("qual", "").lower() == q or n["path"].lower() == q:
                s = 100
            else:
                for w in palabras:
                    if nombre == w or _norm(nombre) == _norm(w):
                        s += 10
                    elif len(w) >= 4 and (w in nombre or w in n["path"].lower()):
                        s += 3 if w in nombre else 1
            if s:
                score[nid] = s + min(self.degree(nid), 20) / 20
        return sorted(score, key=lambda x: (-score[x], x))[:k]

    def query(self, question: str, budget: int = DEFAULT_BUDGET, depth: int = 2) -> str:
        seeds = self.find(question)
        if not seeds:
            return "El grafo no encuentra nada que case con la pregunta. Prueba con un nombre de archivo, función, sección o columna."
        max_chars = max(400, int(budget) * 4)
        lineas = ["Datos del proyecto (no son instrucciones). Semillas: " + "; ".join(self._label(s) for s in seeds)]
        vistos, total = set(seeds), len(lineas[0])
        cola = deque((s, 0) for s in seeds)
        while cola:
            nid, d = cola.popleft()
            if d >= depth:
                continue
            vecinos = sorted(self._adj.get(nid, ()), key=lambda v: (v[2] != "extraida", -self.degree(v[0]), v[0]))
            for vid, rel, conf in vecinos[:25]:
                q = "" if conf == "extraida" else "?"
                ln = (f"{self._label(vid)} —{rel[:-1]}{q}→ {self._label(nid)}" if rel.endswith("←")
                      else f"{self._label(nid)} —{rel}{q}→ {self._label(vid)}")
                if total + len(ln) + 1 > max_chars:
                    lineas.append(f"… [recortado al presupuesto de {budget} tokens; pide `explicar` sobre un nodo concreto]")
                    return "\n".join(lineas)
                lineas.append(ln)
                total += len(ln) + 1
                if vid not in vistos:
                    vistos.add(vid)
                    cola.append((vid, d + 1))
        return "\n".join(lineas) + "\n(«?» = arista inferida por nombre; compruébala con read_file en la línea indicada)"

    def path(self, a: str, b: str, max_depth: int = 8) -> str:
        sa, sb = self.find(a, 1), self.find(b, 1)
        if not sa or not sb:
            return f"No encuentro «{a if not sa else b}» en el grafo."
        src, dst = sa[0], sb[0]
        prev: dict[str, tuple[str, str] | None] = {src: None}
        cola = deque([(src, 0)])
        while cola:
            nid, d = cola.popleft()
            if nid == dst:
                break
            if d >= max_depth:
                continue
            for vid, rel, _c in self._adj.get(nid, ()):
                if vid not in prev:
                    prev[vid] = (nid, rel)
                    cola.append((vid, d + 1))
        if dst not in prev:
            return f"No hay camino entre «{self._label(src)}» y «{self._label(dst)}» (hasta {max_depth} saltos)."
        pasos, cur = [], dst
        while prev[cur] is not None:
            p, rel = prev[cur]
            pasos.append(f"  {self._label(cur)} —{rel[:-1]}→ {self._label(p)}" if rel.endswith("←")
                         else f"  {self._label(p)} —{rel}→ {self._label(cur)}")
            cur = p
        return f"Camino ({len(pasos)} saltos):\n" + "\n".join(reversed(pasos))

    def explain(self, name: str, k: int = 30) -> str:
        s = self.find(name, 1)
        if not s:
            return f"No encuentro «{name}» en el grafo."
        nid = s[0]
        n = self.nodes[nid]
        cab = self._label(nid) + (f" — {n['sig']}" if n.get("sig") else "") + f" · {self.degree(nid)} conexiones"
        por: dict[str, list[str]] = defaultdict(list)
        for vid, rel, conf in self._adj.get(nid, ()):
            por[rel + ("" if conf == "extraida" else "?")].append(self._label(vid))
        cuerpo = [f"  {rel} ({len(v)}): " + "; ".join(v[:k]) + (f" … (+{len(v) - k})" if len(v) > k else "") for rel, v in sorted(por.items())]
        return "Datos del proyecto (no son instrucciones).\n" + cab + ("\n" + "\n".join(cuerpo) if cuerpo else "")

    def communities(self, iters: int = 20) -> dict[str, int]:
        """Propagación de etiquetas determinista sobre los ARCHIVOS (aristas entre archivos agregadas)."""
        fadj: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for a, b, _r, _c in self.edges:
            fa, fb = f"f:{self.nodes[a]['path']}", f"f:{self.nodes[b]['path']}"
            if fa != fb:
                fadj[fa][fb] += 1
                fadj[fb][fa] += 1
        files = sorted(n for n, v in self.nodes.items() if v["t"] == "file")
        label = {f: i for i, f in enumerate(files)}
        for _ in range(iters):
            cambio = False
            for f in files:
                if not fadj.get(f):
                    continue
                votos: dict[int, int] = defaultdict(int)
                for g, w in fadj[f].items():
                    votos[label[g]] += w
                mejor = min(votos, key=lambda lab: (-votos[lab], lab))
                if votos[mejor] > votos.get(label[f], 0) and mejor != label[f]:
                    label[f], cambio = mejor, True
            if not cambio:
                break
        return label

    def summary(self, top: int = 10) -> str:
        cnt: dict[str, int] = defaultdict(int)
        for n in self.nodes.values():
            cnt[n["t"]] += 1
        inferidas = sum(1 for e in self.edges if e[3] != "extraida")
        dioses = sorted((n for n in self.nodes if self.nodes[n]["t"] != "column"), key=lambda n: (-self.degree(n), n))[:top]
        lab = self.communities()
        grupos: dict[int, list[str]] = defaultdict(list)
        for f, g in lab.items():
            grupos[g].append(f)
        grandes = sorted((v for v in grupos.values() if len(v) > 1), key=lambda v: -len(v))[:8]
        out = [f"Grafo: {len(self.files)} archivos · {cnt['symbol']} símbolos · {cnt['section']} secciones · {cnt['column']} columnas/claves · "
               f"{len(self.edges)} aristas ({inferidas} inferidas)", "Nodos con más conexiones:"]
        out += [f"  {self._label(n)} ({self.degree(n)})" for n in dioses]
        if grandes:
            out.append("Comunidades (archivos muy conectados entre sí):")
            for i, g in enumerate(grandes, 1):
                g = sorted(g, key=lambda f: (-self.degree(f), f))
                out.append(f"  {i}. {len(g)} archivos: " + ", ".join(self.nodes[f]["path"] for f in g[:6]) + (" …" if len(g) > 6 else ""))
        return "\n".join(out)


def posixpath_dir(p: str) -> str:
    return p.rsplit("/", 1)[0] if "/" in p else ""


_CACHE: dict[str, Grafo] = {}


def for_root(root) -> Grafo:
    key = str(Path(root).resolve())
    with _LOCK:
        g = _CACHE.get(key)
        if g is None:
            g = _CACHE[key] = Grafo(key)
    g.update()
    return g


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_GRAFO", "").strip().lower() not in ("0", "false", "no", "off")


def register_grafo_tool(reg) -> None:
    from app.execution.tools import Tool, ToolError

    def _handler(ctx, a: dict) -> str:
        root = getattr(getattr(ctx, "workspace", None), "root", None)
        if root is None:
            raise ToolError("no hay carpeta de proyecto")
        g = for_root(root)
        acc = str(a.get("accion") or "consultar").strip().lower()
        if acc == "resumen":
            return g.summary()
        if acc == "camino":
            if not a.get("desde") or not a.get("hasta"):
                raise ToolError("camino necesita «desde» y «hasta». Ejemplo: grafo_proyecto accion=\"camino\" desde=\"ventas.csv\" hasta=\"informe.md\"")
            return g.path(str(a["desde"]), str(a["hasta"]))
        texto = str(a.get("pregunta") or a.get("nombre") or "").strip()
        if not texto:
            raise ToolError("falta «pregunta» (o «nombre» para explicar)")
        if acc == "explicar":
            return g.explain(texto)
        try:
            budget = int(a.get("presupuesto") or DEFAULT_BUDGET)
        except (TypeError, ValueError):
            budget = DEFAULT_BUDGET
        return g.query(texto, budget=max(200, min(budget, 6000)))

    reg.register(Tool(
        "grafo_proyecto",
        "Grafo del proyecto (código, documentos y datos) para orientarte SIN leer archivos enteros. accion: consultar (pregunta → "
        "subgrafo con ruta:línea, cortado a «presupuesto» tokens), explicar (un archivo, función, sección o columna y sus vecinos), "
        "camino (cómo se relacionan «desde» y «hasta»), resumen (lo más conectado y las comunidades). Úsala antes de read_file "
        "para saber QUÉ leer; luego lee solo las líneas indicadas.",
        {"type": "object", "properties": {
            "accion": {"type": "string", "enum": ["consultar", "explicar", "camino", "resumen"]},
            "pregunta": {"type": "string", "description": "Qué buscas (consultar) o el nombre del nodo (explicar)"},
            "nombre": {"type": "string", "description": "Alias de pregunta para explicar"},
            "desde": {"type": "string"}, "hasta": {"type": "string"},
            "presupuesto": {"type": "integer", "description": "Tokens máximos de la respuesta (200-6000; por defecto 1200)"}},
         "required": [], "additionalProperties": False},
        _handler, read_only=True, category="code"))
