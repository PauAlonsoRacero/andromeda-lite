"""Construye el registro completo de herramientas del agente (integradas + documentos + web)."""
from __future__ import annotations

from app.execution.commands import register_run_command
from app.execution.code_tools import register_code_tools
from app.agent.data_sql import register_data_tools
from app.agent.documents import register_document_tools
from app.agent.memory_tools import register_memory_tools
from app.agent.plan import register_plan_tools
from app.agent.docgen import register_docgen_tools
from app.agent.presentations import register_presentation_tools
from app.execution.tools import ToolRegistry, default_registry
from app.agent.sysinfo import register_sysinfo_tools
from app.agent.web import register_web_tools


def build_registry(*, run_command: bool = False, web: bool = True, documents: bool = True, memory: bool = True,
                   memory_write: bool = True, vision: bool = False, images: bool = False, cli: bool = True,
                   subagents: dict | bool | None = None, patch: bool = False) -> ToolRegistry:
    reg = default_registry()
    if documents:
        register_document_tools(reg)
        from app.agent.rag_tools import register_rag_tools
        register_rag_tools(reg)                      # P19: search_docs / read_doc_chunk (proyectos; niveles high/ultra)
    if web:
        register_web_tools(reg)
    if memory:
        register_memory_tools(reg, write=memory_write)       # memory_write sólo si el usuario la activa
    register_sysinfo_tools(reg)
    register_data_tools(reg)                         # 1.4: SQL de solo lectura sobre CSV/Parquet/JSON/Excel (si hay DuckDB)
    register_presentation_tools(reg)                 # 1.4: .pptx con notas (si hay python-pptx)
    register_docgen_tools(reg)                       # Fase 3: create_document (guion declarativo → docx/xlsx/pptx/pdf/md/html)
    from app.artifacts.office_edit import register_office_edit
    register_office_edit(reg)                        # 1.2: edit_document (cambiar un .docx/.pptx/.xlsx que ya existe, por piezas)
    register_code_tools(reg)                         # §4.18-9: find_symbol / read_symbol
    from app.grafo.grafo import enabled as _grafo_on, register_grafo_tool
    if _grafo_on():
        register_grafo_tool(reg)                     # CTX-15D-3: grafo de código, documentos y datos (solo lectura; ANDROMEDA_GRAFO=0 lo quita)
    from app.artifacts.tools import register_artifact_tools
    register_artifact_tools(reg)                     # ART-01: artifact_create/read/patch/export
    register_plan_tools(reg)                         # §4.3-8: plan/todo por conversación (fuera de la ventana)
    _register_context_tool(reg)                       # NEW-119: context_stats (solo lectura; cifras de su propio contexto)
    if vision:                                       # 9.4: solo si hay un modelo con visión instalado
        from app.agent.vision_tools import register_vision_tools
        register_vision_tools(reg)
    if images:                                       # 9.5: solo si el generador externo y un modelo están configurados
        from app.agent.image_tools import register_image_tools
        register_image_tools(reg)
    if patch:                                        # HAR-A02: apply_patch solo en Andromeda Code (hay carpeta)
        from app.execution.tools import register_patch_tool
        register_patch_tool(reg)
    if run_command:                                  # activación explícita del usuario (§4.4)
        register_run_command(reg)
        from app.agent.code_analysis import register_analysis_tool
        register_analysis_tool(reg)                  # NEW-51: análisis como script reproducible (mismos permisos: siempre pregunta)
    if cli:                                          # H4: CLI con perfil, solo si hay sandbox y alguna CLI instalada
        from app.agent.cli_tool import register_cli_tool
        register_cli_tool(reg)
    if subagents is not None and subagents is not False:      # ECO-07: `subagent_run`, solo si hay perfiles aprobados (True = solo anunciarla: matriz)
        from app.harness.subagent_tool import register_subagent_tool
        register_subagent_tool(reg, subagents if isinstance(subagents, dict) else None)
    return reg


def _register_context_tool(reg) -> None:
    import json

    from app.execution.tools import Tool
    from app.context.inspector import inspect

    def _stats(ctx, a: dict) -> str:
        extra = getattr(ctx, "extra", None) or {}
        st = extra.get("context_stats")
        if not st:
            return "Aún no hay medición del contexto en esta sesión."
        v = inspect(st, extra.get("context_usage"))
        out = {k: v[k] for k in ("num_ctx", "used", "reserve", "free", "measured")}
        out["layers"] = {c["layer"]: c["tokens"] for c in v["layers"]}
        out["trimmed"] = [c["layer"] for c in v["layers"] if c["trimmed"]]
        out["warnings"] = [w["text"] for w in v["warnings"]]
        from app.execution.output_compress import gain_report                 # CTX-15D-2: ahorro de los filtros de salida (solo cifras)
        g = gain_report()
        if g["raw_chars"]:
            out["output_compress"] = {"saved_tokens_est": g["saved_tokens_est"], "saved_pct": g["saved_pct"]}
        return json.dumps(out, ensure_ascii=False)
    reg.register(Tool("context_stats", "Consulta cuánto contexto ocupas: tokens por capa (sistema, herramientas, instrucciones, historial…), "
                      "reserva de respuesta, lo que queda libre y avisos de recorte o truncado. Solo cifras; no cambia nada. Úsala antes "
                      "de leer algo muy largo o si sospechas que se perdió parte de la conversación.",
                      {"type": "object", "properties": {}, "required": []}, _stats, read_only=True, category="files"))
