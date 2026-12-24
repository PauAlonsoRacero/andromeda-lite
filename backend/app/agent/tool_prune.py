"""tool_prune.py — menos herramientas para modelos pequeños (lote HARNESS-RONDA2).

Evidencia (banco del 24-nov): phi3.5:3.8b en structured da 43 `llamada_no_autorizada` y 13 `argumentos_invalidos` en tools, y 0 % en
Code; los modelos pequeños eligen peor cuantas más herramientas ven. Aquí se ofrecen solo las relevantes para la tarea:
  · el NÚCLEO del modo (Code: leer/escribir/editar/listar/buscar; chat: leer/listar/buscar);
  · las que el usuario NOMBRA en su mensaje (nunca se quita una herramienta pedida);
  · las `k` más relevantes según el selector único (`mcp/tool_select.rank`: nombre, pista, descripción y BM25).
Solo se activa con `k` del perfil del modelo (ajuste `poda_herramientas` del banco, con evidencia) o `ANDROMEDA_TOOL_PRUNE_K`;
si el usuario ya acotó las herramientas (`only_tools`) no se toca nada.
"""
from __future__ import annotations

import os
import re
from types import SimpleNamespace

NUCLEO = {
    "code": ("read_file", "write_file", "edit_file", "apply_patch", "list_dir", "find_files", "search_files", "grep",
             "run_command"),                                   # 22-dic: solo existe si se ofreció; diferida, el agente no podía probar lo que editaba
    "chat": ("read_file", "list_dir", "find_files", "search_files"),
}


_IDX_TOOLS = ("buscar_simbolo", "referencias", "llamadores", "esquema_archivo")      # IX-04: baratas primero; solo si el índice está activado


def _nucleo(tarea: str) -> set[str]:
    base = set(NUCLEO.get(tarea, NUCLEO["chat"]))
    if tarea == "code" and os.environ.get("ANDROMEDA_CODE_INDEX", "").strip().lower() in ("1", "true", "yes", "on"):
        base |= set(_IDX_TOOLS)
    return base


def k_global() -> int | None:
    try:
        k = int(os.environ.get("ANDROMEDA_TOOL_PRUNE_K", "0"))
    except ValueError:
        return None
    return k if k > 0 else None


def podar(schemas: list[dict], prompt: str, *, k: int | None, tarea: str = "chat") -> list[dict]:
    """Subconjunto de `schemas` (mismo orden). Sin `k`, o con pocas herramientas, devuelve la lista tal cual."""
    nucleo = _nucleo(tarea)
    if not k or len(schemas) <= k + len([s for s in schemas if s["function"]["name"] in nucleo]):
        return schemas
    from app.mcp import tool_select as ts
    cfg = {**ts.load_routing(), "write_tools": [], "excluded_servers": [], "write_by_properties": False}   # aquí no se filtra por política: solo relevancia
    objs = [SimpleNamespace(name=s["function"]["name"], description=s["function"].get("description") or "") for s in schemas]
    elegidas = {t.name for _s, t in ts.rank(objs, prompt or "", cfg)[:k]}
    quedan = nucleo | elegidas | nombradas(schemas, prompt)
    return [s for s in schemas if s["function"]["name"] in quedan]


# ── N3 (4-dic): esquemas DIFERIDOS con ventanas pequeñas ──────────────────────────────────────────────────────────────────────
# 43 esquemas ≈ 3 445 tokens = 42 % de una ventana de 8 192. En vez de quitar capacidades se ofrece el NÚCLEO del modo + las
# herramientas ya usadas/activadas + una herramienta `find_tools` (descripción ESTÁTICA, para no romper el prefijo KV) que, dada una
# consulta, activa las más relevantes: aparecen con su esquema completo en la ronda siguiente. El resto sigue registrado y
# ejecutable por su nombre. Apagable con ANDROMEDA_TOOL_DEFER=0.
FIND_TOOLS = "find_tools"
FIND_TOOLS_SCHEMA = {"type": "function", "function": {
    "name": FIND_TOOLS,
    "description": "Busca y activa herramientas adicionales (web, memoria, documentos, datos, presentaciones…) que no están en la lista.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"}}, "required": ["query"]}}}


def defer_enabled() -> bool:
    return os.environ.get("ANDROMEDA_TOOL_DEFER", "").strip().lower() not in ("0", "false", "no", "off")


# Palabras del usuario que nombran una FAMILIA de herramientas (pruebas reales 08/12/2026: «crea un artefacto…» dejaba `artifact_create`
# diferida y gemma4:12b acababa en bucle con write_file). Solo el trío mínimo para crear y retocar (el resto —export, check, templates—
# sigue a un `find_tools` de distancia): `artifact_create` pesa ≈ 900 tokens por sí sola y ofrecer toda la familia costaba +1 090.
ALIAS_FAMILIAS = ((re.compile(r"\b(artefact\w*|artifact\w*)", re.I), ("artifact_create", "artifact_read", "artifact_patch")),)


def nombradas(schemas: list[dict], prompt: str) -> set[str]:
    """Herramientas que el usuario pide por su nombre exacto (`\\bnombre\\b`) o por una familia conocida («artefacto» → artifact_*)."""
    texto = (prompt or "").lower()
    if not texto:
        return set()
    from app.agent.task_intent import classify
    available = {s["function"]["name"] for s in schemas}
    # Evitar recorrer el prompt con una expresión regular por cada herramienta ausente.
    out = {name for name in available if name.lower() in texto and re.search(rf"\b{re.escape(name.lower())}\b", texto)}
    if "subagent_run" in available and re.search(r"\b(?:sub[ -]?agentes?|sub[ -]?agents?|delega(?:r|te)?|delegaci[oó]n|(?:dos|2|two) (?:editores|editors)|paraleliza(?:r)?)\b", texto):
        out.add("subagent_run")
    if classify(texto).kind == "create_file":
        if re.search(r"\b(docx?|pdf|word|xlsx|excel|pptx?|powerpoint|presentaci[oó]n)\b", texto):
            out |= {"create_document"} & available
        elif re.search(r"\b(html|css|javascript|web|csv|markdown|json|txt)\b", texto):
            out |= {"write_file"} & available
    if re.search(r"\.(docx|pptx|xlsx)\b|\b(word|excel|powerpoint)\b", texto):
        out |= {"edit_document"} & available
    if re.search(r"\b((?:busca|buscar|busques|investiga|consulta|mira|buscame|búscame)(?: en)? (?:internet|la web|la red)|search the web|web search|look online)\b",texto):
        out |= {"web_search", "fetch_url"} & available
    if re.search(r"\b(skills?|habilidades?)\b",texto) or texto.lstrip().startswith("/"):
        out |= {"find_skills","use_skill","skill_resource"} & available
    for rx, familia in ALIAS_FAMILIAS:
        if rx.search(prompt):
            out |= {s["function"]["name"] for s in schemas if s["function"]["name"] in familia}
    return out


def diferir(schemas: list[dict], activos: set[str], *, mode: str, prompt: str = "") -> tuple[list[dict], list[dict]]:
    """(ofrecidos, diferidos): núcleo del modo + activos + las que el usuario nombra en `prompt` + `find_tools`; el orden de `schemas`
    se conserva (prefijo estable). Antes `prompt` no existía y una herramienta pedida por su nombre podía quedar diferida."""
    nucleo = _nucleo("code" if mode == "act" else "chat") | set(activos) | nombradas(schemas, prompt)
    ofrecidos = [s for s in schemas if s["function"]["name"] in nucleo]
    diferidos = [s for s in schemas if s["function"]["name"] not in nucleo]
    if not diferidos:
        return schemas, []
    return [*ofrecidos, FIND_TOOLS_SCHEMA], diferidos


def buscar(diferidos: list[dict], query: str, k: int = 4) -> list[dict]:
    """Los `k` esquemas diferidos más relevantes para la consulta (mismo selector único que la poda)."""
    from app.mcp import tool_select as ts
    cfg = {**ts.load_routing(), "write_tools": [], "excluded_servers": [], "write_by_properties": False}
    objs = [SimpleNamespace(name=s["function"]["name"], description=s["function"].get("description") or "") for s in diferidos]
    por_nombre = {s["function"]["name"]: s for s in diferidos}
    elegidas = [t.name for _s, t in ts.rank(objs, query or "", cfg)[:max(1, min(int(k or 4), 8))]]
    return [por_nombre[n] for n in elegidas if n in por_nombre]
