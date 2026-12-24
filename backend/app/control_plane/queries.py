"""Entrada de las superficies al motor de consultas."""

from app.harness.chat_stream import staircase_stream as staircase_stream
from app.harness.engine import QUERY_ENGINE, QueryContext
from app.harness.query_loop import AgentLoop as AgentLoop, approved_plan_messages as approved_plan_messages


def stream_chat(log, session_id, run_id, incognito, steps):
    """Expone deltas en orden y comparte el id con la proyección del trabajo."""
    return QUERY_ENGINE.stream(QueryContext("chat", log, session_id, run_id, incognito), steps)


async def complete_chat(log, session_id, run_id, incognito, execute):
    return await QUERY_ENGINE.complete(QueryContext("chat", log, session_id, run_id, incognito), execute)


async def complete_artifact(log, artifact_id, execute):
    return await QUERY_ENGINE.complete(QueryContext("artifact", log, f"artifact:{artifact_id}"), execute)


async def complete_mcp_chat(manager, *, log, prompt: str, model: str, system_prompt: str, base_url: str):
    from app.execution.mcp_executor import MCPExecutor

    async def execute(_outcome):
        return await MCPExecutor(manager).run_with_tools(
            prompt=prompt, model_name=model, system_prompt=system_prompt, ollama_url=base_url,
        )

    return await QUERY_ENGINE.complete(QueryContext("chat", log, None), execute)
