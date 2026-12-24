"""templates.py — ART2-017: plantillas declarativas y versionadas (datos JSON, nunca código), con vista previa de texto y listado de solo lectura.

Orígenes: `builtin` (las de cada Kind), `extra` (las de este módulo) y `project` (guardadas por el usuario en
`<datos>/projects/<id>/artifact_templates/<id>.json`). Toda plantilla pasa por `Kind.validate` al guardarse Y al instanciarse.
"""
from __future__ import annotations

import copy
import json
import re
import time

from app.artifacts import kinds as _kinds

SCHEMA = 1
MAX_PROJECT_TEMPLATES = 50
MAX_TEMPLATE_BYTES = 256 * 1024
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


class TemplateError(ValueError):
    pass


def _h(t, text, level=1):
    return {"type": t, "level": level, "text": text} if t == "heading" else {"type": t, "text": text}


EXTRA: dict[str, dict[str, dict]] = {
    "docs": {
        "propuesta_doc": {"name": "Propuesta", "description": "Contexto, propuesta, plazos y siguientes pasos.", "content": {
            "title": "Propuesta", "blocks": [_h("heading", "Contexto"), _h("paragraph", "Describe la situación y el problema."), _h("heading", "Propuesta"),
                                             {"type": "list", "items": ["Qué se propone", "Cómo se hará", "Qué se necesita"]}, _h("heading", "Plazos"),
                                             _h("paragraph", "Fechas y entregables."), _h("heading", "Siguientes pasos"), {"type": "list", "ordered": True, "items": ["Decidir", "Empezar"]}]}},
        "readme": {"name": "README", "description": "Descripción, instalación y uso de un proyecto.", "content": {
            "title": "Proyecto", "blocks": [_h("heading", "Qué es"), _h("paragraph", "Una frase sobre el proyecto."), _h("heading", "Instalación", 2),
                                            {"type": "code", "language": "bash", "text": "pip install ."}, _h("heading", "Uso", 2), _h("paragraph", "Ejemplo mínimo.")]}},
    },
    "slides": {
        "pitch": {"name": "Pitch", "description": "Problema, solución, tracción y petición.", "content": {
            "title": "Pitch", "theme": {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937"}, "slides": [
                {"layout": "title", "title": "Pitch", "subtitle": "Una línea que lo resume"},
                {"layout": "bullets", "title": "Problema", "bullets": ["Quién lo sufre", "Cuánto cuesta"]},
                {"layout": "bullets", "title": "Solución", "bullets": ["Qué hacemos", "Por qué es mejor"]},
                {"layout": "bullets", "title": "Petición", "bullets": ["Qué pedimos", "Para qué"]}]}},
    },
    "sheet": {
        "gastos_mensuales": {"name": "Gastos mensuales", "description": "Categorías por mes con total.", "content": {
            "columns": 4, "rows": [["Categoría", "Enero", "Febrero", "Total"], ["Vivienda", 0, 0, "=SUM(B2:C2)"], ["Comida", 0, 0, "=SUM(B3:C3)"], ["Total", "=SUM(B2:B3)", "=SUM(C2:C3)", "=SUM(D2:D3)"]]}},
    },
}


def _meta(type_: str, tid: str, name: str, desc: str, version: int, source: str) -> dict:
    return {"id": tid, "type": type_, "name": name, "description": desc, "version": version, "source": source}


def preview(type_: str, content: dict) -> dict:
    """Vista previa de TEXTO (sin renderizar nada ni ejecutar nada): resumen + hasta 12 líneas."""
    lines: list[str] = []
    if type_ == "slides":
        lines = [f"{i + 1}. [{s.get('layout')}] {s.get('title', '')}" for i, s in enumerate(content.get("slides", []))]
        summary = f"{len(content.get('slides', []))} diapositivas"
    elif type_ == "docs":
        bl = content.get("blocks", [])
        lines = [("#" * int(b.get("level", 1)) + " " + b.get("text", "")) if b.get("type") == "heading" else f"({b.get('type')})" for b in bl]
        summary = f"{len(bl)} bloques"
    elif type_ == "sheet":
        lines = [" | ".join("" if c is None else str(c) for c in r) for r in content.get("rows", [])]
        summary = f"{content.get('columns')} columnas × {len(content.get('rows', []))} filas"
    elif type_ == "design":
        lines = [f"{b.get('name', b.get('id'))} ({b.get('width')}×{b.get('height')})" for b in content.get("artboards", [])]
        summary = f"{len(lines)} artboards"
    elif type_ == "data":
        lines = [f"{w.get('kind')}: {w.get('sql')}" for w in content.get("widgets", [])]
        summary = f"{len(lines)} widgets"
    else:
        summary = type_
    return {"summary": summary, "lines": [str(x)[:120] for x in lines[:12]]}


def _project_dir(data_dir, pid: str):
    from pathlib import Path

    from app.memory.projects import _ID_OK
    if not pid or not _ID_OK.match(str(pid)):
        raise TemplateError("id de proyecto no válido")
    return Path(data_dir) / "projects" / pid / "artifact_templates"


def _project_rows(data_dir, pid: str | None) -> list[dict]:
    if not pid:
        return []
    d = _project_dir(data_dir, pid)
    out = []
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(row, dict) and _ID.match(str(row.get("id", ""))) and row.get("type"):
                out.append(row)
        except (OSError, ValueError):
            continue
    return out


def catalog(data_dir=None, project_id: str | None = None, type_: str | None = None) -> list[dict]:
    """Listado de solo lectura con vista previa. No crea ni modifica nada."""
    out = []
    for k in _kinds.all_kinds():
        if type_ and k.name != type_:
            continue
        for tid, content in k.templates.items():
            out.append({**_meta(k.name, tid, tid, "", 1, "builtin"), "preview": preview(k.name, content)})
        for tid, row in EXTRA.get(k.name, {}).items():
            out.append({**_meta(k.name, tid, row["name"], row["description"], 1, "extra"), "preview": preview(k.name, row["content"])})
    if data_dir and project_id:
        for row in _project_rows(data_dir, project_id):
            if type_ and row["type"] != type_:
                continue
            out.append({**_meta(row["type"], row["id"], row.get("name", row["id"]), row.get("description", ""), int(row.get("version", 1)), "project"),
                        "preview": preview(row["type"], row.get("content") or {})})
    return out


def content_of(type_: str, tid: str, data_dir=None, project_id: str | None = None) -> dict:
    """Contenido VALIDADO de una plantilla (copia). Lanza TemplateError si no existe o ya no valida."""
    k = _kinds.get(type_)
    if tid in EXTRA.get(type_, {}):
        c = copy.deepcopy(EXTRA[type_][tid]["content"])
    elif tid in k.templates:
        c = copy.deepcopy(k.templates[tid])
    else:
        row = next((r for r in _project_rows(data_dir, project_id) if r["id"] == tid and r["type"] == type_), None) if data_dir and project_id else None
        if row is None:
            raise TemplateError(f"plantilla «{tid}» no encontrada para {type_}")
        c = copy.deepcopy(row.get("content") or {})
    try:
        return k.validate(c)
    except ValueError as exc:
        raise TemplateError(f"la plantilla «{tid}» ya no es válida: {exc}") from exc


def known(type_: str, tid: str | None) -> bool:
    return bool(tid) and (tid in EXTRA.get(type_, {}))


def instantiate(store, type_: str, tid: str, title: str = "", *, data_dir=None, project_id: str | None = None, actor: str = "user") -> dict:
    """Crea el artefacto con ESA plantilla (ni cae en la primera si no existe)."""
    c = content_of(type_, tid, data_dir, project_id)
    return store.create(type_, title or tid, c, actor=actor)


def save_project_template(data_dir, project_id: str, type_: str, tid: str, name: str, description: str, content: dict) -> dict:
    """Guarda una plantilla de proyecto (declarativa; versión +1 si ya existía). Se valida con el Kind del tipo."""
    if not _ID.match(str(tid or "")):
        raise TemplateError("id de plantilla: minúsculas, números, - o _ (≤ 40)")
    k = _kinds.get(type_)
    try:
        content = k.validate(copy.deepcopy(content))
    except ValueError as exc:
        raise TemplateError(f"contenido no válido: {exc}") from exc
    raw = json.dumps(content, ensure_ascii=False)
    if len(raw.encode("utf-8")) > MAX_TEMPLATE_BYTES:
        raise TemplateError("la plantilla pesa demasiado")
    d = _project_dir(data_dir, project_id)
    rows = _project_rows(data_dir, project_id)
    prev = next((r for r in rows if r["id"] == tid), None)
    if prev is None and len(rows) >= MAX_PROJECT_TEMPLATES:
        raise TemplateError("demasiadas plantillas en el proyecto")
    row = {"schema": SCHEMA, "id": tid, "type": type_, "name": " ".join(str(name or tid).split())[:80], "description": " ".join(str(description or "").split())[:300],
           "version": (int(prev.get("version", 1)) + 1) if prev else 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "content": content}
    from app.data.version_store import atomic_write
    atomic_write(d / f"{tid}.json", json.dumps(row, ensure_ascii=False).encode("utf-8"))
    return {k2: v for k2, v in row.items() if k2 != "content"}


def register_template_tool(reg) -> None:
    """Herramienta de SOLO LECTURA: lista las plantillas disponibles (con vista previa de texto) para orientar al modelo."""
    from app.execution.tools import Tool, _obj, _str

    def _tool(ctx, a):
        rows = catalog(None, None, str(a.get("type") or "") or None)
        return "\n".join(f"{r['type']}/{r['id']} (v{r['version']}, {r['source']}): {r['name']} · {r['preview']['summary']}" for r in rows) or "sin plantillas"
    reg.register(Tool("artifact_templates", "Lista las plantillas de artefactos (tipo/id, resumen). Úsala antes de artifact_create con «template».",
                      {**_obj({"type": _str("Filtrar por tipo (docs, slides, sheet, design, data, page)")}), "additionalProperties": False}, _tool, read_only=True, category="artifact"))
