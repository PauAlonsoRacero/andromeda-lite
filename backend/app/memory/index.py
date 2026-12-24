"""
memory/index.py — la memoria como «archivos» con un índice (§4.6, §4.17-4).

Equivalente a la *auto memory* de Claude Code: un ÍNDICE corto (una línea por archivo de memoria) entra siempre
en la capa ④ del contexto, y el contenido de cada archivo se lee BAJO DEMANDA con `memory_read`. Así la memoria
puede crecer sin comerse la ventana.

  · Un «archivo» es el de `memory.structure` (sección/archivo: `tu/perfil`, `temas/gustos`, `personas/marc`).
  · El índice se corta a 200 líneas / 25 KB (el resto se encuentra con `memory_search`).
  · Lo que escribe el propio modelo (`memory_write`) se marca con origen «ai» para que el usuario lo revise.
  · El índice es estable entre turnos (sólo cambia si cambia la memoria) y no contiene la hora: es cacheable.
"""
from __future__ import annotations

import re
import time

from app.memory import structure as st

MAX_LINES = 200
MAX_BYTES = 25_000
SUMMARY_CHARS = 100


def _fecha(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else ""


def file_path(sec: str, archivo: str) -> str:
    return f"{sec}/{archivo.split(':', 1)[1] if archivo.startswith('persona:') else archivo}"


def parse_path(path: str) -> tuple[str, str] | None:
    """'temas/gustos' → ('temas','gustos'); 'personas/marc' → ('personas','persona:marc'). None si no existe esa sección."""
    p = (path or "").strip().strip("/")
    m = re.fullmatch(r"([a-z]+)/([\w\-.:]+)", p)
    if not m or m.group(1) not in st.SECCIONES:
        return None
    sec, arch = m.group(1), m.group(2)
    if sec == "personas":
        arch = arch if arch.startswith("persona:") else f"persona:{arch}"
    return sec, arch


def build_index(profile, stable: bool = False, exclude: frozenset | set | None = None) -> str:
    """Texto de la capa ④. Vacío si no hay memoria. `stable=True` (Fase 2.1): sin fechas ni contadores, para que el prefijo del prompt
    sea idéntico byte a byte mientras no cambie el CONTENIDO."""
    if profile is None:
        return ""
    datos = st.build(profile)
    lineas: list[str] = []
    for sec in datos["sections"]:
        for f in sec["files"]:
            if exclude and f"file:{file_path(sec['id'], f['id'])}" in exclude:
                continue                                            # «No usar en este chat»
            resumen = f["summary"][:SUMMARY_CHARS].rstrip()
            fecha = _fecha(f["updated"])
            meta = "" if stable else f" ({len(f['facts'])} datos{', ' + fecha if fecha else ''})"
            lineas.append(f"- {file_path(sec['id'], f['id'])}{meta}: {resumen}")
    manual = (datos.get("manual") or "").strip()
    if manual:
        lineas.insert(0, f"- notas-del-usuario (texto libre): {manual[:SUMMARY_CHARS].rstrip()}")
    if not lineas:
        return ""
    out, total = [], 0
    for ln in lineas[:MAX_LINES]:
        total += len(ln.encode("utf-8")) + 1
        if total > MAX_BYTES:
            break
        out.append(ln)
    omitidas = len(lineas) - len(out)
    cab = ("Memoria del usuario (índice). Lee un archivo con memory_read(path); busca con memory_search(query)."
           + (f" [{omitidas} archivos más sin listar: usa memory_search]" if omitidas else ""))
    return cab + "\n" + "\n".join(out)


def build_core(profile, exclude: frozenset | set | None = None) -> str:
    """Capa «núcleo» (opt-in): los datos que el usuario fijó, siempre en contexto. Vacío si no fijó ninguno."""
    if profile is None or not hasattr(profile, "get_core"):
        return ""
    facts = profile.get().get("facts", {})
    lineas = [f"- {facts[k].strip()}" for k in profile.get_core()
              if k in facts and facts[k].strip() and not (exclude and f"core:{k}" in exclude)]
    if not lineas:
        return ""
    return "Núcleo de memoria (datos que el usuario fijó; siempre válidos hasta que los cambie):\n" + "\n".join(lineas)


def read_file(profile, path: str) -> str:
    if (path or "").strip() in ("", "index", "indice", "índice"):
        return build_index(profile) or "(la memoria está vacía)"
    if (path or "").strip().strip("/") == "notas-del-usuario":
        return (profile.get().get("manual") or "(vacío)")
    pa = parse_path(path)
    if pa is None:
        raise ValueError(f"ruta de memoria no válida: «{path}». Usa el formato sección/archivo del índice (p. ej. temas/gustos).")
    lineas = st.file_lines(profile, *pa)
    if not lineas:
        return f"(el archivo {path} está vacío o no existe; mira el índice con memory_read(path=''))"
    return "\n".join(f"- {x}" for x in lineas)


def write_line(profile, path: str, text: str, *, origin: str = "ai") -> str:
    """Añade UN dato a un archivo de memoria. Devuelve la clave. Lanza ValueError si no es válido."""
    pa = parse_path(path)
    if pa is None:
        raise ValueError(f"ruta de memoria no válida: «{path}». Usa sección/archivo del índice (p. ej. temas/gustos).")
    from app.memory.normalize import clean_fact, es_preferencia_de_idioma
    texto = clean_fact(text)
    if len(texto) < 4:
        raise ValueError("el dato es demasiado corto")
    if es_preferencia_de_idioma(texto):                      # una sola preferencia de idioma: la nueva sustituye a la anterior
        profile.upsert_fact("idioma", texto, origin=origin)
        return "idioma"
    sec, arch = pa
    base = ("persona:" + arch.split(":", 1)[1]) if arch.startswith("persona:") else st.BASE_DE_ARCHIVO.get(arch, "nota")
    clave = st.fact_key(base, texto)
    profile.upsert_fact(clave, texto, origin=origin)
    return clave
