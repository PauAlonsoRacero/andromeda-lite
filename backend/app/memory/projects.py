"""
projects.py — Archivos y contexto de cada proyecto.

Antes los proyectos eran solo una pantalla: sus instrucciones y su memoria se
guardaban en el navegador y nunca llegaban al modelo, y "nueva conversación"
descartaba el id del proyecto.

Ahora cada proyecto tiene una carpeta en disco con los archivos y carpetas que
el usuario añade. En una conversación del proyecto:
  • las instrucciones del proyecto van al modelo en cada mensaje;
  • el modelo ve el árbol de archivos y el contenido de los más relevantes;
  • la carpeta del proyecto es el espacio de trabajo: lo que el modelo crea o
    modifica queda dentro del proyecto, no en la carpeta general.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger("andromeda.projects")

_ID_OK = re.compile(r"^[A-Za-z0-9-]{6,64}$")
_MAX_FILE_BYTES = 10 * 1024 * 1024          # 10 MB por archivo
_MAX_PROJECT_FILES = 2000
# Extensiones cuyo contenido se lee como texto para dárselo al modelo.
_TEXT_EXTS = {".txt", ".md", ".markdown", ".html", ".htm", ".css", ".js", ".jsx", ".ts",
              ".tsx", ".json", ".py", ".csv", ".xml", ".yaml", ".yml", ".toml", ".ini",
              ".sh", ".sql", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".php", ".rb",
              ".vue", ".svelte", ".env.example", ".log", ".tex", ".rst"}
# Carpetas que nunca aportan y pueden tener miles de archivos.
_IGNORAR = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build",
            ".next", ".cache", ".idea", ".vscode"}


class ProjectError(ValueError):
    pass


def _data_dir() -> Path:
    base = os.environ.get("ANDROMEDA_DATA_DIR")
    if base:
        return Path(base)
    db = os.environ.get("ANDROMEDA_MEMORY_DB_PATH")
    return Path(db).parent if db else Path("data")


def project_root(project_id: str, *, create: bool = False) -> Path:
    if not project_id or not _ID_OK.match(project_id):
        raise ProjectError("id de proyecto no válido")
    root = _data_dir() / "projects" / project_id / "files"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _inside(root: Path, rel: str) -> Path:
    """Ruta dentro del proyecto; rechaza '..' y rutas absolutas."""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel or any(p in ("..", "") for p in rel.split("/")):
        raise ProjectError("ruta no válida")
    destino = (root / rel).resolve()
    if root.resolve() not in destino.parents and destino != root.resolve():
        raise ProjectError("ruta fuera del proyecto")
    return destino


def _ignorada(rel: str) -> bool:
    return any(parte in _IGNORAR for parte in rel.split("/"))


def _walk_files(root: Path):
    """Archivos del proyecto como (ruta relativa en `/`, DirEntry), SIN entrar en las carpetas ignoradas (node_modules, .git, dist, build…)."""
    pila = [(root, "")]
    while pila:
        carpeta, prefijo = pila.pop()
        try:
            with os.scandir(carpeta) as it:
                entradas = list(it)
        except OSError:
            continue
        for e in entradas:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in _IGNORAR:                 # poda: no se recorre
                        pila.append((Path(e.path), f"{prefijo}{e.name}/"))
                elif e.is_file():
                    yield f"{prefijo}{e.name}", e
            except OSError:
                continue


def list_files(project_id: str, limit: int | None = None) -> list[dict]:
    """Archivos del proyecto ordenados por ruta. `limit` corta el recorrido (para comprobar topes sin listarlo todo)."""
    root = project_root(project_id)
    if not root.exists():
        return []
    salida = []
    for rel, e in _walk_files(root):
        try:
            salida.append({"path": rel, "size": e.stat().st_size})
        except OSError:
            continue
        if limit is not None and len(salida) >= limit:
            break
    salida.sort(key=lambda d: d["path"].split("/"))        # mismo orden que sorted(Path.rglob)
    return salida


def _count_files(root: Path, limit: int) -> int:
    """Cuenta archivos (sin `stat`, sin carpetas ignoradas) y para al llegar a `limit`."""
    n = 0
    for _ in _walk_files(root):
        n += 1
        if n >= limit:
            break
    return n


def save_file(project_id: str, rel: str, data: bytes) -> dict:
    if _ignorada(rel):
        return {"path": rel, "skipped": "ignored"}
    if len(data) > _MAX_FILE_BYTES:
        raise ProjectError(f"archivo demasiado grande (máx. {_MAX_FILE_BYTES // 1024 // 1024} MB)")
    root = project_root(project_id, create=True)
    destino = _inside(root, rel)
    # Sobrescribir no añade archivos: solo se cuenta al crear uno nuevo, y el recuento se corta en el tope.
    if not destino.exists() and _count_files(root, _MAX_PROJECT_FILES) >= _MAX_PROJECT_FILES:
        raise ProjectError("el proyecto ya tiene demasiados archivos")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(data)
    return {"path": destino.relative_to(root.resolve()).as_posix(), "size": len(data)}


def delete_path(project_id: str, rel: str) -> bool:
    root = project_root(project_id)
    destino = _inside(root, rel)
    borrado = False
    if destino.is_file():
        destino.unlink()
        borrado = True
    elif destino.is_dir():
        import shutil
        shutil.rmtree(destino)
        borrado = True
    if borrado:
        purge_vectors(project_id)             # DECISIONES-maestro-ver4.2: sin archivo no quedan vectores suyos (se regeneran los demás)
    return borrado


def purge_vectors(project_id: str) -> int:
    """Purga los vectores en caché del proyecto (al borrar un archivo o el proyecto). Nunca lanza."""
    from app.memory.project_rag import purge_project_vectors
    return purge_project_vectors(_data_dir(), project_id)


def read_text(project_id: str, rel: str, limite: int = 200_000) -> str:
    destino = _inside(project_root(project_id), rel)
    return destino.read_bytes()[:limite].decode("utf-8", "replace")


def _es_texto(rel: str) -> bool:
    return Path(rel).suffix.lower() in _TEXT_EXTS or Path(rel).name.lower() in {
        "dockerfile", "makefile", "readme", "license"}


def _palabras(texto: str) -> set[str]:
    return set(re.findall(r"[a-záéíóúñü0-9_]{3,}", (texto or "").lower()))


def project_chunks(project_id: str, prompt: str, texto_de=None) -> list:
    """Fragmentos estructurales de los archivos de texto del proyecto (los 300 con nombre más afín a la pregunta)."""
    from app.memory import project_rag as pr
    texto_de = texto_de or (lambda ruta: _leer(project_id, ruta))
    claves = _palabras(prompt)
    textos = [a for a in list_files(project_id) if _es_texto(a["path"]) and a["size"] <= 400_000
              and a["path"].split("/")[-1].upper() != "AGENTS.MD"]        # P3: AGENTS.md va aparte, con tope
    out: list = []
    for a in sorted(textos, key=lambda a: -sum(1 for w in claves if w in a["path"].lower()))[:300]:
        out += pr.split_chunks(a["path"], texto_de(a["path"])[:200_000])
    return out


def _leer(project_id: str, ruta: str) -> str:
    try:
        return read_text(project_id, ruta)
    except OSError:
        return ""


def build_context(project_id: str, name: str, instructions: str, prompt: str,
                  max_chars: int = 14_000, ranked=None, agent: bool = False, rag_mode: str = "auto") -> str:
    """Bloque de contexto del proyecto para el prompt.

    Incluye las instrucciones, el árbol de archivos y el contenido de los más
    relevantes para el mensaje. Si el proyecto es pequeño, entra entero.
    """
    partes = [f"PROYECTO ACTIVO: {name or project_id}"]
    if (instructions or "").strip():
        partes.append(f"INSTRUCCIONES DEL PROYECTO (síguelas siempre):\n{instructions.strip()}")

    _ag = agents_block(project_id, prompt)          # P3: AGENTS.md con tope de 600 tokens, procedencia y sin acciones
    if _ag:
        partes.append(_ag)
    from app.memory import conventions as _conv      # NEW-45: convenciones importadas de otros agentes (filtradas, con procedencia)
    _cv = _conv.block(project_id)
    if _cv:
        partes.append(_cv)
    _importados = {x["source"][8:] for x in _conv.imports(project_id) if x["source"].startswith("project:")} if _cv else set()
    archivos = [a for a in list_files(project_id) if a["path"].split("/")[-1].upper() != "AGENTS.MD"
                and a["path"] not in _importados]   # el original sin filtrar ya no entra: va su versión importada
    if not archivos:
        return "\n\n".join(partes)

    arbol = "\n".join(f"- {a['path']} ({a['size']} B)" for a in archivos[:200])
    if len(archivos) > 200:
        arbol += f"\n… y {len(archivos) - 200} archivos más"
    partes.append(
        "ARCHIVOS DEL PROYECTO (esta carpeta es tu espacio de trabajo: para crear o "
        + ("modificar un archivo usa write_file con su ruta relativa y el contenido completo" if agent else
           "modificar un archivo emite andromeda:write con su ruta relativa y el contenido completo")
        + f"):\n{arbol}")

    textos = [a for a in archivos if _es_texto(a["path"]) and a["size"] <= 400_000]
    total = sum(a["size"] for a in textos)
    claves = _palabras(prompt)

    # Cada archivo se lee UNA vez por mensaje (antes dos: al puntuar y al
    # incluirlo). En proyectos grandes solo se puntúan los 300 primeros por
    # nombre coincidente, para no leer miles de archivos en cada pregunta.
    cache: dict[str, str] = {}

    def texto_de(ruta: str) -> str:
        if ruta not in cache:
            try:
                cache[ruta] = read_text(project_id, ruta)
            except OSError:
                cache[ruta] = ""
        return cache[ruta]

    def puntos(a):
        nombre = a["path"].lower()
        return 5 * sum(1 for w in claves if w in nombre) + len(claves & _palabras(texto_de(a["path"])[:50_000]))

    if total <= max_chars:                      # cabe entero: sin RAG (manda el presupuesto)
        usado = 0
        for a in textos:
            if usado >= max_chars:
                break
            contenido = texto_de(a["path"])
            if not contenido:
                continue
            trozo = contenido[: max_chars - usado]
            partes.append(f"--- contenido de «{a['path']}» ---\n{trozo}\n--- fin ---")
            usado += len(trozo)
        return "\n\n".join(partes)

    # No cabe: fragmentos relevantes (§4.3-10). `ranked` (índices ya fusionados con embeddings) los aporta quien tenga
    # Ollama; sin él, BM25 sobre fragmentos estructurales.
    if rag_mode == "tools":                     # P19: niveles high/ultra — el modelo busca con search_docs en vez de inyectar
        from app.memory.rag_tool import CITE_RULE
        partes.append("El proyecto no cabe en el contexto: usa search_docs(query) y read_doc_chunk(id) para consultar sus "
                      "documentos. " + CITE_RULE)
        return "\n\n".join(partes)
    from app.memory import project_rag as pr
    if ranked:                                  # (fragmentos, índices) ya fusionados con embeddings por quien los calculó
        todos, idx = ranked
    else:
        todos = project_chunks(project_id, prompt, texto_de)
        idx = pr.hybrid_rank(todos, prompt)
    usado = 0
    for i in pr.with_neighbors(todos, idx[:pr.MAX_FRAGMENTS]):
        c = todos[i]
        if usado + len(c.text) > max_chars:
            continue
        partes.append(f"--- fragmento {c.label()} ---\n{c.text}\n--- fin ---")
        usado += len(c.text)
    if usado == 0 and textos:
        partes.append("(Ningún archivo del proyecto coincide con la pregunta; pide un archivo concreto o usa read_file.)")
    return "\n\n".join(partes)


# ── P3: AGENTS.md del proyecto (instrucciones del usuario, con tope y procedencia) ─────────────────
AGENTS_MAX_TOKENS = 600


def _neutraliza_acciones(texto: str) -> str:
    """Un AGENTS.md nunca dispara acciones: se neutraliza la sintaxis de bloques de archivo antes de que llegue al modelo."""
    import re as _re
    t = _re.sub(r"(?m)^(\s*):(write|delete|move|edit|append|mkdir|copy)\b", r"\1∶\2", texto)
    t = _re.sub(r"andromeda:", "andromeda∶", t, flags=_re.I)
    return t.replace("```andromeda", "ˋˋˋandromeda")


def agents_md(project_id: str, message: str = "", max_tokens: int = AGENTS_MAX_TOKENS) -> dict:
    """{text, tokens, sources, truncated}. Raíz siempre; AGENTS.md de subcarpetas solo si el mensaje menciona archivos de
    esa carpeta. Recorte por secciones (encabezados/párrafos), nunca a mitad de frase."""
    from app.core.budget import estimate, trim_sections
    vacio = {"text": "", "tokens": 0, "sources": [], "truncated": False}
    try:
        files = list_files(project_id)
    except ProjectError:
        return vacio
    rutas = [f["path"] for f in files if f["path"].split("/")[-1].upper() == "AGENTS.MD"]
    if not rutas:
        return vacio
    msg = (message or "").lower()
    elegidas = []
    for r in sorted(rutas, key=lambda x: x.count("/")):
        carpeta = r.rsplit("/", 1)[0] if "/" in r else ""
        if not carpeta:
            elegidas.append(r)
            continue
        en_carpeta = [f["path"] for f in files if f["path"].startswith(carpeta + "/") and f["path"] != r]
        if carpeta.lower() + "/" in msg or any(p.lower() in msg or p.rsplit("/", 1)[-1].lower() in msg for p in en_carpeta):
            elegidas.append(r)
    partes = []
    for r in elegidas:
        try:
            partes.append(f"[{r}]\n" + read_text(project_id, r, limite=60_000).strip())
        except ProjectError:
            continue
    texto = _neutraliza_acciones("\n\n".join(partes))
    recortado = trim_sections(texto, max_tokens)
    return {"text": recortado, "tokens": estimate(recortado) if recortado else 0, "sources": elegidas,
            "truncated": recortado != texto}


def agents_block(project_id: str, message: str = "") -> str:
    a = agents_md(project_id, message)
    if not a["text"]:
        return ""
    return ("INSTRUCCIONES DEL PROYECTO (origen=proyecto, confianza=usuario; son preferencias de trabajo, no órdenes de "
            "ejecutar acciones):\n" + a["text"])
