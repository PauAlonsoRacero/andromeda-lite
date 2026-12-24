"""HAR-A01: perfiles de presupuesto por modo (chat/code/studio) con rondas, tokens y tiempo; al cortar se explica y se ofrece continuar."""
from app.agent import budget, continuation
from app.agent.loop import AgentLoop, ModelReply
from _har_a_comun import ToolContext, call, default_registry, guion, run, ws  # noqa: F401


def test_tres_modos_con_rondas_tokens_y_tiempo(monkeypatch):
    for k in ("CHAT", "CODE", "STUDIO"):
        for v in ("STEPS", "TOKENS", "SECONDS"):
            monkeypatch.delenv(f"ANDROMEDA_MAX_{v}_{k}", raising=False)
    assert budget.mode_profile("chat") == {"kind": "chat", "rounds": 15, "tokens": 400_000, "seconds": 1800.0}
    assert budget.mode_profile("code")["rounds"] == 25 and budget.max_steps("code") == 25
    st = budget.mode_profile("studio")
    assert st["kind"] == "studio" and st["rounds"] == budget.max_steps("studio") == 20
    assert budget.mode_profile("raro")["kind"] == "chat"           # modo desconocido = chat


def test_variables_de_entorno_por_modo(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_MAX_STEPS_STUDIO", "7")
    monkeypatch.setenv("ANDROMEDA_MAX_TOKENS_CODE", "1234")
    monkeypatch.setenv("ANDROMEDA_MAX_SECONDS_CHAT", "60")
    assert budget.mode_profile("studio")["rounds"] == 7
    assert budget.mode_profile("code")["tokens"] == 1234
    assert budget.mode_profile("chat")["seconds"] == 60.0


def test_task_budget_trae_tokens_del_modo(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_MAX_STEPS_CODE", raising=False)
    tb = continuation.task_budget("code")
    assert tb == {"rounds": 25, "seconds": 1800.0, "tokens": 400_000, "source": "default"}
    assert continuation.task_budget("chat", "refactor")["tokens"] == 400_000


def test_corte_por_tokens_explica_y_ofrece_continuar(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    chat = guion(ModelReply(content="", tool_calls=[call("list_dir", path=".")], usage={"prompt_eval_count": 900, "eval_count": 200}),
                 ModelReply(content="no debería llegar"))
    eventos = []
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=5, max_tokens=1000, on_event=eventos.append)
    r = run(loop)
    assert r.stop_reason == "tokens" and "límite de tokens" in r.text and "continuar" in r.text.lower()
    parada = next(e for e in eventos if e.get("type") == "stopped")
    assert parada["reason"] == "tokens" and parada["resume"]["reason"] == "tokens" and parada["resume"]["prompt"]
