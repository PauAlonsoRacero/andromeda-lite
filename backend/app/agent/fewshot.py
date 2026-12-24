"""fewshot.py — un ejemplo de llamada correcta de la herramienta más probable, SOLO en la 1.ª ronda y solo en gamas baja/media (TC-FEW).

Evidencia del banco del 26-nov (modo structured): `sin_llamada` con la petición clara en flint:40b, mimo-v2.6:9b, gemma4:12b y gemma3:27b
(ambigua-1, multi-correo-2, simple-leer-0…): el modelo describe en «message» lo que haría en vez de llamar. Con pocos ejemplos los modelos
pequeños pasan de no producir JSON útil a producirlo (Small Models, Big Tasks, arXiv 2504.19277: deepseek-coder-1.3B 0 → 56 % de
exactitud con 3 ejemplos; LangChain, «Few-shot prompting to improve tool-calling»). Aquí es UN ejemplo (coste ≈ 60–90 tokens) y NUNCA
con texto del usuario (así no puede colarse una inyección): el ejemplo sale del esquema de la herramienta (`coerce.example_args`).
La herramienta se elige con el selector único (`mcp/tool_select.rank`) sobre la petición. Gama por tamaño del tag (`:8b`, `:3.8b`…):
bajo ≤ 4,5 B · medio ≤ 14,5 B; mayores o sin tamaño → nada (salvo que la ficha de familia pida ejemplos y la gama sea conocida).
Solo `structured`: en native la plantilla del modelo ya trae su propio formato y un ejemplo ajeno puede estorbar (sin medir).
Apagado: `ANDROMEDA_FEWSHOT=0`. Nº de ejemplos: `ANDROMEDA_FEWSHOT_K` (1–2).
"""
from __future__ import annotations

import json
import os
import re
from types import SimpleNamespace

BAJO_MAX_B, MEDIO_MAX_B = 4.5, 14.5          # hipótesis (gamas del catálogo: bajo/medio/alto/extremo)


def solo_ambiguas() -> bool:
    """AND-46: con `ANDROMEDA_FEWSHOT_ONLY_AMBIGUOUS=1` el ejemplo solo se da a herramientas ambiguas (otra con nombre o descripción
    muy parecidos). Por defecto APAGADO: sin medir éxito/coste con modelo real no se cambia el comportamiento actual."""
    return os.environ.get("ANDROMEDA_FEWSHOT_ONLY_AMBIGUOUS", "").strip().lower() in ("1", "true", "yes", "si", "sí", "on")


AMBIGUA_NOMBRE, AMBIGUA_DESC = 0.8, 0.5        # umbrales de parecido (hipótesis; se calibran con eval)


def _bolsa(texto: str) -> set[str]:
    return {w for w in _palabras(texto) if len(w) > 3}


def ambiguas(schemas: list[dict]) -> set[str]:
    """AND-46: nombres de herramientas que se pueden confundir con otra del conjunto: nombre parecido (difflib) o descripciones con
    mucho vocabulario común (Jaccard). Determinista y sin modelo."""
    import difflib
    fs = [s["function"] for s in schemas]
    bolsas = {f["name"]: _bolsa(f.get("description") or "") for f in fs}
    out: set[str] = set()
    for i, a in enumerate(fs):
        for b in fs[i + 1:]:
            na, nb = a["name"], b["name"]
            ba, bb = bolsas[na], bolsas[nb]
            jac = len(ba & bb) / len(ba | bb) if ba and bb else 0.0
            if difflib.SequenceMatcher(None, na, nb).ratio() >= AMBIGUA_NOMBRE or jac >= AMBIGUA_DESC:
                out.update((na, nb))
    return out


def coste_tokens(schemas: list[dict], prompt: str, model: str | None) -> int:
    """Tokens estimados (estimador del proyecto) que añade el bloque de ejemplos para esta petición."""
    from app.mcp.tool_budget import est_tokens
    return est_tokens(bloque(schemas, prompt, model))


def conservar_ejemplos(con: dict, sin: dict, *, margen_exito: float = 0.0) -> bool:
    """AND-46 (límite de la ficha): conservar los ejemplos solo si mejoran la tasa de éxito. `con`/`sin` = {"ok": n, "n": n, "tokens": media}.
    Sin muestras en alguno de los dos → False (no hay evidencia). Un empate de éxito no compensa el coste extra."""
    if not con.get("n") or not sin.get("n"):
        return False
    return con["ok"] / con["n"] > sin["ok"] / sin["n"] + margen_exito


def activo() -> bool:
    return os.environ.get("ANDROMEDA_FEWSHOT", "").strip().lower() not in ("0", "false", "no", "off")


def parametros_b(model: str | None) -> float | None:
    """Tamaño en miles de millones por el tag («gemma4:12b» → 12; «qwen3.6:35b-a3b» → 35; sin tag con tamaño → None)."""
    if not model:
        return None
    tag = str(model).lower().split(":", 1)[1] if ":" in str(model) else ""
    m = re.match(r"(\d+(?:\.\d+)?)b", tag)
    return float(m.group(1)) if m else None


def gama(model: str | None) -> str | None:
    b = parametros_b(model)
    if b is None:
        return None
    return "bajo" if b <= BAJO_MAX_B else "medio" if b <= MEDIO_MAX_B else "alto"


def k_ejemplos(model: str | None) -> int:
    """0 = ninguno. Env fija el máximo (1–2); la ficha de familia puede pedir menos (0 = devstral/gpt-oss)."""
    if not activo() or gama(model) not in ("bajo", "medio"):
        return 0
    try:
        tope = max(0, min(2, int(os.environ.get("ANDROMEDA_FEWSHOT_K", "").strip() or 2)))
    except ValueError:
        tope = 2
    from app.providers import family_profile
    k = min(tope, 2 if gama(model) == "bajo" else 1)
    f = family_profile.perfil(model)
    return min(k, int(f["ejemplos"])) if f else k


# Verbos de la petición → herramienta del núcleo (es/ca/en). El selector genérico (`tool_select.rank`) puntúa mal los verbos de archivos
# («Lee el archivo» → move; medido en el banco simulado 1-dic), así que para el núcleo manda esta tabla y el selector solo ordena el resto.
_CUES: list[tuple[str, tuple[str, ...]]] = [
    ("edit_file", ("edita", "editar", "cambia", "cambiar", "corrige", "corregir", "reemplaza", "sustituye", "modifica", "arregla", "edit", "fix", "replace", "change")),
    ("write_file", ("crea", "crear", "escribe", "escribir", "guarda", "genera", "create", "write", "save", "make")),
    ("search_files", ("busca", "buscar", "encuentra", "localiza", "search", "grep", "find", "cerca")),
    ("list_dir", ("lista", "listar", "enumera", "contenido de la carpeta", "list", "ls")),
    ("read_file", ("lee", "leer", "abre", "abrir", "muestra", "ensename", "read", "open", "show", "cat", "llegeix")),
    ("copy", ("copia", "copiar", "duplica", "copy", "duplicate")),
    ("move", ("mueve", "mover", "renombra", "renombrar", "move", "rename")),
    ("delete", ("borra", "borrar", "elimina", "eliminar", "delete", "remove")),
]


def _palabras(prompt: str) -> list[str]:
    import unicodedata
    t = unicodedata.normalize("NFD", (prompt or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z]+", t)


_SOCIAL = {"hola", "hey", "hi", "hello", "buenas", "buenos", "buen", "bon", "bona", "dia", "dias", "tarde", "tardes", "nit", "noches", "noche",
           "morning", "afternoon", "evening", "good", "gracias", "gracies", "thanks", "thank", "you", "vale", "ok", "okay", "perfecto", "genial",
           "adios", "adeu", "bye", "chao", "que", "tal", "como", "estas", "eso", "es", "todo", "nada", "mas", "por", "favor", "claro",
           "si", "no", "bien", "muy", "gran", "muchas", "molt", "moltes", "up", "whats", "sup"}


def es_saludo(prompt: str) -> bool:
    """AND-46: cortesía/saludo/agradecimiento sin contenido de tarea (todas las palabras son sociales): nunca pide herramienta."""
    pal = _palabras(prompt)
    return bool(pal) and len(pal) <= 8 and all(w in _SOCIAL for w in pal)


def probables(schemas: list[dict], prompt: str, k: int) -> list[dict]:
    """Los `k` esquemas más probables para la petición, de forma determinista: 1.º verbos del núcleo por orden de aparición en la
    petición, 2.º, solo si ninguno aparece, el mejor del selector único entre el resto (MCP, documentos…). Sin señal → [] (mejor sin ejemplo que con uno engañoso)."""
    if k <= 0 or not schemas or es_saludo(prompt):
        return []
    por_nombre = {s["function"]["name"]: s for s in schemas}
    pal = _palabras(prompt)
    hallados: list[tuple[int, str]] = []
    for nombre, cues in _CUES:
        if nombre not in por_nombre:
            continue
        pos = [i for i, w in enumerate(pal) if w in cues]
        if pos:
            hallados.append((min(pos), nombre))
    elegidas = [por_nombre[n] for _i, n in sorted(hallados)]
    if solo_ambiguas():                                                   # AND-46: ejemplo solo si la herramienta es ambigua
        amb = ambiguas(schemas)
        elegidas = [e for e in elegidas if e["function"]["name"] in amb]
    elegidas = elegidas[:k]
    if not elegidas and not (solo_ambiguas() and hallados):               # solo sin verbo de archivos: un ranking flojo no debe rellenar
        try:
            from app.mcp import tool_select as ts
            otros = [s for s in schemas if s["function"]["name"] not in {c[0] for c in _CUES}]
            cfg = {**ts.load_routing(), "write_tools": [], "excluded_servers": [], "write_by_properties": False}
            objs = [SimpleNamespace(name=s["function"]["name"], description=s["function"].get("description") or "") for s in otros]
            for _p, t in ts.rank(objs, prompt or "", cfg)[:1]:
                elegidas.append(por_nombre[t.name])
        except Exception:                                                 # noqa: BLE001 — sin selector, solo el núcleo
            pass
    return elegidas


def bloque(schemas: list[dict], prompt: str, model: str | None) -> str:
    """Texto para añadir al aviso structured ("" si no procede). Sin contenido del usuario."""
    k = k_ejemplos(model)
    if not k:
        return ""
    from app.providers.tool_arguments import example_args
    lineas = []
    for s in probables(schemas, prompt, k):
        f = s["function"]
        ej = {"message": "", "tool_calls": [{"name": f["name"], "arguments": example_args(f.get("parameters") or {})}]}
        lineas.append("  " + json.dumps(ej, ensure_ascii=False))
    if not lineas:
        return ""
    return ("Ejemplo de llamada correcta (los valores son de muestra: usa los de la petición; «message» vacío cuando llamas):\n"
            + "\n".join(lineas) + "\n")
