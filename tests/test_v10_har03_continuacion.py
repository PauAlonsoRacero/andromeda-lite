"""HAR-03: presupuesto por perfil y continuación visible al cortar por rondas, tokens o tiempo (sin perder el hilo)."""
import asyncio

from app.agent import continuation as ct
from app.agent.loop import AgentLoop, ModelReply
from app.agent.plan import PlanStore, register_plan_tools
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


def run(c):
    return asyncio.run(c)


def test_presupuesto_por_perfil_y_valor_por_defecto():
    b = ct.task_budget("code", "resumir")
    assert b["source"] == "profile" and 1 <= b["rounds"] < ct.task_budget("code", "refactor")["rounds"]
    d = ct.task_budget("code", None)
    assert d["source"] == "default" and d["rounds"] == 25 and d["seconds"] > 0
    assert ct.task_budget("chat", "no-existe")["source"] == "default"       # perfil desconocido: el de siempre


def test_presupuesto_configurable_por_entorno(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_BUDGET_INFORME_ROUNDS", "5")
    monkeypatch.setenv("ANDROMEDA_BUDGET_INFORME_SECONDS", "basura")
    b = ct.task_budget("code", "informe")
    assert b["rounds"] == 5 and b["seconds"] == ct.PROFILE_BUDGET["informe"][1]


def test_estado_de_continuacion_resume_plan_y_archivos():
    plan = [{"text": "Leer", "status": "done"}, {"text": "Escribir", "status": "in_progress"}, {"text": "Probar", "status": "pending"}]
    s = ct.continuation("rounds", plan, ["a.py", "b.py", "a.py"], 8)
    assert s["done"] == 1 and s["total"] == 3 and s["pending"] == ["Escribir", "Probar"] and s["touched"] == ["a.py", "b.py"]
    assert "Escribir" in s["prompt"] and "no repitas" in s["prompt"].lower()
    assert ct.continuation("loop", plan, [], 3) is None                      # solo se ofrece continuar si el corte fue por límite


def test_sin_plan_el_estado_sigue_siendo_util():
    s = ct.continuation("time", [], [], 4)
    assert s["total"] == 0 and "continúa" in s["prompt"].lower()


def test_tarea_larga_se_reanuda_sin_perder_contexto(tmp_path):
    """Primera pasada cortada por rondas con un plan a medias; la segunda recibe el estado y termina; el plan sigue siendo el mismo."""
    store = PlanStore(None)
    pasos = [{"text": "Leer", "status": "done"}, {"text": "Escribir", "status": "in_progress"}, {"text": "Probar", "status": "pending"}]
    vistos = []

    async def chat(msgs, opts):
        vistos.append([str(m.get("content")) for m in msgs])
        if "ÚLTIMO TURNO" in str(msgs[-1].get("content")):
            return ModelReply("Llevo leído; falta escribir y probar.", [])
        if any("Continúa la tarea" in c for c in vistos[-1]):
            return ModelReply("Terminé: escribí y probé.", [])
        if len(vistos) == 1:
            return ModelReply("", [{"name": "update_plan", "arguments": {"items": pasos}}])
        return ModelReply("", [{"name": "list_dir", "arguments": {}}])

    def mk(n):
        reg = default_registry()
        register_plan_tools(reg)
        return AgentLoop(reg, chat, ToolContext(Workspace(root=tmp_path, versions=False), extra={"plan_store": store, "conv_id": "c"}),
                         tool_mode="native", max_rounds=n, plan_store=store, conv_id="c")

    l1 = mk(3)
    r1 = run(l1.run([{"role": "user", "content": "haz X"}]))
    assert r1.stop_reason == "rounds"
    ev = next(e for e in l1.events if e["type"] == "stopped")
    assert ev["resume"]["pending"] == ["Escribir", "Probar"] and ev["resume"]["done"] == 1
    l2 = mk(5)
    r2 = run(l2.run([{"role": "user", "content": "haz X"}, {"role": "user", "content": ev["resume"]["prompt"]}]))
    assert r2.text.startswith("Terminé") and not r2.hit_limit
    assert any("Plan vigente" in c and "Escribir" in c for c in vistos[-1])      # el plan reinyectado: no se pierde nada relevante


def test_cancelar_sigue_disponible_al_cortar(tmp_path):
    async def chat(msgs, opts):
        return ModelReply("", [{"name": "list_dir", "arguments": {}}])
    loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="native", max_rounds=50)
    loop.cancel.set()
    assert run(loop.run([{"role": "user", "content": "x"}])).cancelled
