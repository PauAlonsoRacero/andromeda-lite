"""Nombres de tipos de evento en UN solo módulo, y su correspondencia con las convenciones OpenTelemetry GenAI.

Las convenciones OTel GenAI están en estado «Development» (pueden cambiar): el mapa es informativo y NO se exporta nada por OTLP."""
from __future__ import annotations

LLM_CALL = "llm_call"
TOOL_CALL_STARTED = "tool_call_started"
TOOL_CALL_FINISHED = "tool_call_finished"
TODO_UPDATE = "todo_update"
FILE_READ = "file_read"
FILE_WRITE = "file_write"
WEB_SEARCH = "web_search"
WEB_FETCH = "web_fetch"
MEMORY_INJECT = "memory_inject"
SKILL_LOAD = "skill_load"
SKILL_RUN = "skill_run"
APPROVAL = "approval"
COMPACTION = "compaction"
OUTPUT_CREATED = "output_created"
CLAIM_UNVERIFIED = "claim_unverified"
POLICY_DENIED = "policy_denied"
STATE_CHANGE = "state_change"
REWIND = "rewind"
STEP_REOPENED = "step_reopened"
TURN_STARTED = "turn_started"
TURN_FINISHED = "turn_finished"

EVENT_TYPES = frozenset({
    TURN_STARTED, TURN_FINISHED,
    LLM_CALL, TOOL_CALL_STARTED, TOOL_CALL_FINISHED, TODO_UPDATE, FILE_READ, FILE_WRITE, WEB_SEARCH, WEB_FETCH,
    MEMORY_INJECT, SKILL_LOAD, SKILL_RUN, APPROVAL, COMPACTION, OUTPUT_CREATED, CLAIM_UNVERIFIED, POLICY_DENIED, STATE_CHANGE, REWIND, STEP_REOPENED,
})

# Solo informativo. Operaciones de gen_ai.operation.name: chat, execute_tool, invoke_agent…
OTEL_GENAI = {
    LLM_CALL: "chat",
    TOOL_CALL_STARTED: "execute_tool",
    TOOL_CALL_FINISHED: "execute_tool",
}

# Herramienta del agente → tipo(s) de evento derivado(s) además de tool_call_*.
TOOL_KIND = {
    "read_file": FILE_READ, "list_dir": FILE_READ, "find_files": FILE_READ, "search_files": FILE_READ, "find_symbol": FILE_READ,
    "read_document": FILE_READ, "leer_documento": FILE_READ, "query_data": FILE_READ,
    "write_file": FILE_WRITE, "edit_file": FILE_WRITE, "apply_patch": FILE_WRITE, "copy": FILE_WRITE, "move": FILE_WRITE, "delete": FILE_WRITE,
    "create_presentation": FILE_WRITE, "create_document": FILE_WRITE, "edit_document": FILE_WRITE,
    "use_skill": SKILL_LOAD, "memory_read": MEMORY_INJECT, "memory_search": MEMORY_INJECT,
    "memory_edit": MEMORY_INJECT, "memory_forget": MEMORY_INJECT,
    "memory_write": MEMORY_INJECT,            # con payload.state == "updated" (panel «Usado»: Actualizada)
    "fetch_url": WEB_FETCH,
    "web_search": WEB_SEARCH,
}
