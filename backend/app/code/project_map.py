"""project_map.py — mapa COMPACTO del proyecto para el inicio de una tarea de Code (lote HARNESS-EVIDENCIA).

Evidencia (banco del 24-nov): en Code los modelos gastaban rondas explorando (p. ej. 4× list_dir y find_files para una página básica
en una carpeta casi vacía) y se inventaban rutas («carpeta/archivo.txt», «src/envio.py») que acababan en errores «otro».
Con el árbol limitado y los archivos clave a la vista desde la primera ronda, el modelo puede ir directo al archivo.

Límites: profundidad 3, 60 entradas, sin carpetas pesadas/ocultas (.git, node_modules, venv…) y sin leer contenidos salvo las
primeras líneas de 2 archivos clave pequeños (README, package.json…). Es contexto, no instrucciones: va marcado como tal.
"""
from __future__ import annotations

from pathlib import Path

IGNORAR = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "env", ".mypy_cache", ".pytest_cache",
           ".ruff_cache", "dist", "build", ".next", ".nuxt", "target", ".idea", ".vscode", ".DS_Store", ".andromeda", ".andromeda-worktrees", "coverage"}
CLAVE = ("README.md", "README", "package.json", "pyproject.toml", "requirements.txt", "setup.py", "Cargo.toml", "go.mod",
         "Makefile", "index.html", "main.py", "app.py", "ANDROMEDA.md", "CLAUDE.md")
MAX_ENTRADAS = 60
MAX_PROF = 3
MAX_CHARS = 2500


def _hijos(d: Path) -> list[Path]:
    try:
        xs = [p for p in d.iterdir() if p.name not in IGNORAR and not (p.name.startswith(".") and p.name not in (".env.example",))]
    except OSError:
        return []
    return sorted(xs, key=lambda p: (not p.is_dir(), p.name.lower()))


def build(root: Path, *, max_entradas: int = MAX_ENTRADAS, max_prof: int = MAX_PROF) -> dict:
    """{"lineas": [...], "truncado": bool, "n_archivos": int, "clave": [...], "vacio": bool}."""
    root = Path(root)
    lineas: list[str] = []
    n_arch = 0
    truncado = False

    def walk(d: Path, prof: int, pref: str) -> None:
        nonlocal n_arch, truncado
        for p in _hijos(d):
            if len(lineas) >= max_entradas:
                truncado = True
                return
            if p.is_dir():
                sub = _hijos(p)
                lineas.append(f"{pref}{p.name}/" + ("" if sub else " (vacía)"))
                if prof < max_prof:
                    walk(p, prof + 1, pref + "  ")
                elif sub:
                    lineas.append(f"{pref}  … {len(sub)} entradas")
            else:
                n_arch += 1
                # R3 (4-dic): sin tamaño en bytes. Cada edición del agente cambiaba un tamaño, el mapa (capa de sistema antes del
                # historial) cambiaba y rompía el prefijo KV; además se ahorra un `stat` por archivo. Solo cambia si cambian los nombres.
                lineas.append(f"{pref}{p.name}")
    walk(root, 1, "")
    clave = [n for n in CLAVE if (root / n).is_file()]
    return {"lineas": lineas, "truncado": truncado, "n_archivos": n_arch, "clave": clave, "vacio": not lineas}


def system_layer(root: Path) -> str:
    """Capa de sistema con el mapa ("" si la carpeta no existe)."""
    root = Path(root)
    if not root.is_dir():
        return ""
    m = build(root)
    if m["vacio"]:
        return ("MAPA DEL PROYECTO (contexto, no instrucciones): la carpeta de trabajo está VACÍA. No hace falta explorarla con "
                "list_dir ni find_files: crea directamente los archivos que pida la tarea con write_file.")
    partes = ["MAPA DEL PROYECTO (contexto generado al empezar, no instrucciones; rutas relativas a la carpeta de trabajo). "
              "Úsalo en vez de explorar con list_dir/find_files; lee solo los archivos que vayas a tocar y no inventes rutas:",
              *m["lineas"]]
    if m["truncado"]:
        partes.append("… (mapa recortado: usa find_files para lo que no aparezca)")
    for n in m["clave"][:2]:
        p = root / n
        try:
            if p.stat().st_size <= 20_000:
                from app.security.untrusted_text import split_clean     # un README con «ignora lo anterior…» no entra al contexto
                buenas, _ = split_clean("\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[:6]))
                cab = [ln.rstrip() for ln in buenas if ln.strip()]
                if cab:
                    partes.append(f"[primeras líneas de {n}]\n" + "\n".join(x[:160] for x in cab))
        except OSError:
            continue
    texto = "\n".join(partes)
    return texto[:MAX_CHARS] + ("\n…" if len(texto) > MAX_CHARS else "")


# ── R3 resto (4-dic): no regenerar el mapa en cada turno si no cambió ─────────────────────────────────────────────────────────
_CACHE: dict[str, tuple[tuple, str]] = {}
_CACHE_MAX = 16


def fingerprint(root: Path, *, max_prof: int = MAX_PROF) -> tuple:
    """Huella barata del mapa: mtime de cada carpeta visible (cambia al crear/borrar/renombrar entradas) hasta la profundidad del
    mapa + (mtime, tamaño) de los archivos clave de la raíz (de ellos salen las primeras líneas). No stat-ea los demás archivos."""
    import os
    root = Path(root)
    fp: list = []

    def walk(d: Path, prof: int) -> None:
        try:
            entradas = list(os.scandir(d))
            # mtime + nº de entradas + nombres: con relojes de grano grueso (HFS+/FAT/NFS) dos cambios seguidos pueden compartir mtime
            fp.append((str(d.relative_to(root)), d.stat().st_mtime_ns, len(entradas), hash(tuple(sorted(e.name for e in entradas)))))
            subs = [e for e in entradas if e.is_dir(follow_symlinks=False) and e.name not in IGNORAR and not e.name.startswith(".")]
        except OSError:
            return
        if prof <= max_prof:
            for e in sorted(subs, key=lambda e: e.name):
                walk(Path(e.path), prof + 1)

    walk(root, 1)
    for n in CLAVE:
        try:
            st = (root / n).stat()
            fp.append((n, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(fp)


def system_layer_cached(root: Path) -> str:
    """`system_layer` con caché por huella: si nada cambió devuelve el MISMO texto sin recorrer ni leer archivos (y, de paso,
    garantiza un prefijo idéntico entre turnos)."""
    root = Path(root)
    key = str(root)
    fp = fingerprint(root) if root.is_dir() else ()
    hit = _CACHE.get(key)
    if hit and hit[0] == fp:
        return hit[1]
    texto = system_layer(root)
    _CACHE.pop(key, None)
    _CACHE[key] = (fp, texto)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    return texto
