"""Fase 1.4 — presupuestos, detector escalonado de repeticiones, libro de efectos y reanudación."""
import asyncio
import os
import random
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from app.agent import budget
from app.agent.loop import AgentLoop, ModelReply
from app.agent.resume import interrupted_runs, replay_class, resume_message
from app.agent.tools import Tool, ToolContext, ToolRegistry, default_registry
from app.core.workspace import Workspace
from app.eventlog.store import EventLog

ROOT = Path(__file__).resolve().parent.parent


def run(c):
    return asyncio.run(c)


def call(name, **a):
    return ModelReply("", [{"name": name, "arguments": a}])


def _loop(tmp_path, chat, registry=None, **kw):
    return AgentLoop(registry or default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="native", **kw)


# ── presupuestos ───────────────────────────────────────────────────────────────
def test_presupuestos_por_defecto_y_configurables(monkeypatch):
    assert budget.max_steps("chat") == 15 and budget.max_steps("code") == 25 and budget.tool_timeout() == 60.0
    monkeypatch.setenv("ANDROMEDA_MAX_STEPS_CHAT", "7")
    monkeypatch.setenv("ANDROMEDA_TOOL_TIMEOUT", "0")
    assert budget.max_steps("chat") == 7 and budget.tool_timeout() is None
    monkeypatch.setenv("ANDROMEDA_MAX_STEPS_CHAT", "basura")
    assert budget.max_steps("chat") == 15


def test_ultimo_turno_va_sin_herramientas_y_responde_con_texto(tmp_path):
    opts_vistas = []

    async def chat(msgs, opts):
        opts_vistas.append(opts)
        if "ÚLTIMO TURNO" in str(msgs[-1].get("content")):
            return ModelReply("He leído dos carpetas; falta revisar la tercera.", [{"name": "list_dir", "arguments": {}}])
        return call("list_dir", path=f"d{len(opts_vistas)}")

    loop = _loop(tmp_path, chat, max_rounds=3)
    r = run(loop.run([{"role": "user", "content": "explora"}]))
    assert r.text.startswith("He leído") and r.hit_limit and r.stop_reason == "rounds"
    assert "tools" in opts_vistas[0] and "tools" not in opts_vistas[-1]          # el último turno no ofrece herramientas
    assert sum(1 for e in loop.events if e["type"] == "tool") == 2               # la llamada devuelta en el último turno se descartó


def test_si_el_ultimo_turno_viene_vacio_queda_el_texto_de_limite(tmp_path):
    async def chat(msgs, opts):
        return ModelReply("") if "ÚLTIMO TURNO" in str(msgs[-1].get("content")) else call("list_dir", path="x")
    r = run(_loop(tmp_path, chat, max_rounds=2).run([{"role": "user", "content": "a"}]))
    assert r.stop_reason == "rounds" and "máximo de rondas" in r.text


def test_herramienta_lenta_se_corta_a_los_segundos_configurados(tmp_path):
    reg = ToolRegistry()
    reg.register(Tool("lenta", "d", {"type": "object", "properties": {}}, lambda c, a: (time.sleep(0.6), "ok")[1], read_only=True))
    it = iter([call("lenta"), ModelReply("vale")])

    async def chat(msgs, opts):
        return next(it)
    loop = _loop(tmp_path, chat, registry=reg, tool_timeout=0.1)
    t0 = time.monotonic()
    r = run(loop.run([{"role": "user", "content": "x"}]))
    ev = next(e for e in loop.events if e["type"] == "tool")
    assert not ev["ok"] and "superó el límite" in ev["result"] and "comprueba el estado" in ev["result"]
    assert time.monotonic() - t0 < 5 and r.text == "vale"


# ── detector escalonado 2/3/3/6 ────────────────────────────────────────────────
def test_repeticion_avisa_a_la_segunda_y_para_a_la_tercera(tmp_path):
    llamadas = []

    async def chat(msgs, opts):
        llamadas.append(msgs)
        return call("list_dir", path="mismo")
    loop = _loop(tmp_path, chat, max_rounds=10)
    loop._replanned = True                                    # 15.1: con la replanificación ya gastada, se para como antes
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "loop" and len(llamadas) == 3
    aviso = [e for e in loop.events if e["type"] == "loop_warning"]
    assert len(aviso) == 1 and aviso[0]["kind"] == "repeat"
    assert "AVISO" in str(llamadas[2][-1]["content"])                            # el modelo vio el aviso en el resultado de la 2.ª


def test_fallos_seguidos_de_la_misma_herramienta_avisan_a_los_3_y_paran_a_los_6():
    d = budget.RepetitionDetector()
    niveles = [d.observe_result("t", False) for _ in range(6)]
    assert niveles == ["ok", "ok", "warn", "warn", "warn", "stop"]
    d.observe_result("t", True)
    assert d.observe_result("t", False) == "ok"                                  # un acierto reinicia la cuenta


def test_una_escritura_invalida_las_repeticiones_previas(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    it = iter([call("read_file", path="a.txt"), call("write_file", path="a.txt", content="y"), call("read_file", path="a.txt"),
               call("read_file", path="a.txt"), ModelReply("ok")])

    async def chat(msgs, opts):
        return next(it)
    loop = _loop(tmp_path, chat, max_rounds=10)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.text == "ok" and r.stop_reason is None


def _trace_verdict(trace) -> str:
    d = budget.RepetitionDetector()
    worst = "ok"
    for name, args, ok, writes in trace:
        n1 = d.observe_call(name, args)
        n2 = d.observe_result(name, ok)
        if writes:
            d.note_change()
        for n in (n1, n2):
            if n == "stop":
                return "stop"
            if n == "warn":
                worst = "warn"
    return worst


def _bucles():
    out = []
    for i in range(10):     # misma llamada idéntica en bucle (con ruido de otras llamadas en medio)
        t = [("read_file", {"path": f"p{i}"}, True, False)]
        t += [("list_dir", {"path": "."}, True, False), ("read_file", {"path": f"p{i}"}, True, False)] * 2
        out.append(t)
    for i in range(10):     # misma herramienta fallando con argumentos distintos
        out.append([("fetch_url", {"url": f"https://x/{k}{i}"}, False, False) for k in range(7)])
    for i in range(5):      # intercalado de dos llamadas idénticas
        out.append([("search_files", {"query": "a"}, True, False), ("search_files", {"query": "b"}, True, False)] * 3)
    return out


def _legitimas():
    out = []
    for i in range(10):     # exploración con argumentos distintos
        out.append([("read_file", {"path": f"f{k}"}, True, False) for k in range(8)])
    for i in range(5):      # leer, editar, volver a leer para verificar, y repetir ese ciclo
        out.append([("read_file", {"path": "a"}, True, False), ("edit_file", {"path": "a"}, True, True)] * 3)
    for i in range(5):      # un fallo suelto y luego acierta con otros argumentos
        out.append([("fetch_url", {"url": "u1"}, False, False), ("fetch_url", {"url": "u2"}, True, False), ("write_file", {"path": "z"}, True, True)])
    for i in range(5):      # búsquedas distintas intercaladas con listados
        out.append([x for k in range(4) for x in (("list_dir", {"path": f"d{k}"}, True, False), ("search_files", {"query": f"q{k}"}, True, False))])
    return out


def test_30_trazas_sinteticas_de_bucles_detectadas_y_0_falsos_positivos():
    bucles, legit = _bucles(), _legitimas()
    detectados = sum(1 for t in bucles if _trace_verdict(t) != "ok")
    falsos = [i for i, t in enumerate(legit) if _trace_verdict(t) != "ok"]
    assert len(bucles) >= 25 and detectados / len(bucles) >= 0.90, f"detectados {detectados}/{len(bucles)}"
    assert not falsos, f"falsos positivos en trazas legítimas {falsos}"


# ── libro de efectos y reanudación ───────────────────────────────────────────────
def test_clases_de_reanudacion_fallan_cerrado():
    assert replay_class("read_file", read_only=True) == "safe"
    assert replay_class("write_file") == "ask" and replay_class("delete") == "unsafe" and replay_class("run_command") == "unsafe"
    assert replay_class("herramienta_nueva") == "unsafe"                          # desconocida = unsafe
    assert replay_class("mcp_x_get_thing", read_only=True) == "unsafe"           # «solo lectura» por el nombre no basta


def test_el_bucle_registra_started_con_clase_y_aprobaciones(tmp_path):
    lg = EventLog(tmp_path / "e.db")
    it = iter([call("write_file", path="a.txt", content="x"), ModelReply("hecho")])

    async def chat(msgs, opts):
        return next(it)
    loop = _loop(tmp_path, chat, eventlog=lg, session_id="s", run_id="r1")
    run(loop.run([{"role": "user", "content": "x"}]))
    lg.flush()
    evs = lg.events("s")
    assert [e["payload"].get("state") for e in evs if e["type"] == "state_change"][0] == "started"
    st = next(e for e in evs if e["type"] == "tool_call_started")["payload"]
    assert st["replay"] == "ask" and st["target"] == "a.txt" and st["call_id"] == "c1"
    assert interrupted_runs(evs) == []                                             # terminó: no está interrumpida


def _eventos_de_una_ejecucion(lg, sid, rid, cortar_en=None, unsafe_pendiente=False):
    seq = [("state_change", {"state": "started"}),
           ("tool_call_started", {"name": "read_file", "call_id": "c1", "target": "a.md", "replay": "safe"}),
           ("tool_call_finished", {"name": "read_file", "call_id": "c1", "ok": True}),
           ("tool_call_started", {"name": "write_file", "call_id": "c2", "target": "b.md", "replay": "ask"}),
           ("tool_call_finished", {"name": "write_file", "call_id": "c2", "ok": True}),
           ("tool_call_started", {"name": "delete" if unsafe_pendiente else "move", "call_id": "c3", "target": "c.md", "replay": "unsafe"}),
           ("tool_call_finished", {"name": "delete" if unsafe_pendiente else "move", "call_id": "c3", "ok": True}),
           ("state_change", {"state": "done"})]
    for t, p in seq[:cortar_en]:
        lg.append(sid, t, p, run_id=rid)


def test_100_cierres_simulados_siempre_interrumpido_y_0_reejecuciones_unsafe(tmp_path):
    rnd = random.Random(7)
    lg = EventLog(tmp_path / "e.db")
    interrumpidas = 0
    for i in range(100):
        corte = rnd.randint(1, 8)                                                 # el proceso muere tras `corte` eventos (1..8)
        _eventos_de_una_ejecucion(lg, f"s{i}", f"r{i}", corte, unsafe_pendiente=True)
        runs = interrupted_runs(lg.events(f"s{i}"))
        if corte < 8:
            assert len(runs) == 1 and runs[0]["status"] == "interrumpido", (i, corte)
            interrumpidas += 1
            msg = resume_message(runs[0])
            for c in runs[0]["pending"]:
                if c["replay"] == "unsafe":
                    assert c in runs[0]["blocked"] and "NO la repitas" in msg           # nunca se pide repetir una unsafe
                    assert "puedes repetirla" not in msg.split(c["name"], 1)[1].split("\n", 1)[0]
        else:
            assert runs == []                                                    # llegó al estado final: no hay tarjeta
    assert interrumpidas >= 80                                                    # con el generador fijo, la mayoría se corta antes del final


def test_kill_9_real_de_un_proceso_deja_la_ejecucion_interrumpida(tmp_path):
    prog = textwrap.dedent(f"""
        import os, signal, sys
        sys.path.insert(0, {str(ROOT / "backend")!r})
        from app.eventlog.store import EventLog
        lg = EventLog({str(tmp_path / "k.db")!r})
        lg.append("s", "state_change", {{"state": "started"}}, run_id="r")
        lg.append("s", "tool_call_started", {{"name": "delete", "call_id": "c1", "target": "x", "replay": "unsafe"}}, run_id="r")
        os.kill(os.getpid(), signal.SIGKILL)
    """)
    p = subprocess.run([sys.executable, "-c", prog], capture_output=True)
    assert p.returncode == -signal.SIGKILL
    runs = interrupted_runs(EventLog(tmp_path / "k.db").events("s"))
    assert len(runs) == 1 and runs[0]["status"] == "interrumpido" and runs[0]["blocked"][0]["name"] == "delete"


def test_api_interrumpidas_descartar_y_reanudar(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    from app.eventlog import get_eventlog
    lg = get_eventlog(tmp_path)
    _eventos_de_una_ejecucion(lg, "sx", "r1", 6, unsafe_pendiente=True)
    _eventos_de_una_ejecucion(lg, "sx", "r2", 3)
    with TestClient(create_app()) as c:
        runs = c.get("/api/session/sx/interrupted").json()["runs"]
        assert {r["run_id"] for r in runs} == {"r1", "r2"}
        assert c.post("/api/session/sx/runs/r2/discard").json() == {"ok": True}
        assert [r["run_id"] for r in c.get("/api/session/sx/interrupted").json()["runs"]] == ["r1"]
        j = c.post("/api/session/sx/runs/r1/resume").json()
        assert "NO la repitas" in j["message"] and j["blocked"] == ["delete"]
        assert c.get("/api/session/sx/interrupted").json()["runs"] == []              # reanudada: la tarjeta desaparece
        assert c.post("/api/session/sx/runs/r1/resume").status_code == 404           # y no se puede reanudar dos veces


def test_incognito_no_deja_rastro_en_disco_para_reanudar(tmp_path):
    lg = EventLog(tmp_path / "e.db")
    lg.append("i", "state_change", {"state": "started"}, run_id="r", incognito=True)
    assert EventLog(tmp_path / "e.db").events("i") == []                           # otro proceso (tras un cierre) no ve nada que reanudar


def test_un_trabajo_que_sigue_corriendo_no_cuenta_como_interrumpido(tmp_path, monkeypatch):
    """Recargar la página con el agente trabajando no es un cierre inesperado: no debe salir la tarjeta."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    from app.agent.jobs import Job
    from app.eventlog import get_eventlog
    _eventos_de_una_ejecucion(get_eventlog(tmp_path), "sv", "vivo", 3)
    with TestClient(create_app()) as c:
        assert len(c.get("/api/session/sv/interrupted").json()["runs"]) == 1
        c.app.state.agent_jobs = type("JM", (), {"_jobs": {"vivo": Job(id="vivo", status="running")}})()
        assert c.get("/api/session/sv/interrupted").json()["runs"] == []



# ── 15.1 · replanificar antes de parar ─────────────────────────────────────────────────────────────────────────────
def test_replan_se_recupera_tras_el_aviso(tmp_path):
    """Repite 3 veces → en vez de parar recibe el aviso; si cambia de enfoque y responde, la tarea termina bien."""
    n = {"i": 0}

    async def chat(msgs, opts):
        n["i"] += 1
        if n["i"] <= 3:
            return call("list_dir", path="mismo")
        return ModelReply("Listo: cambié de enfoque.", [])
    loop = _loop(tmp_path, chat, max_rounds=10)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason in (None, "") and "cambié de enfoque" in r.text
    assert [e for e in loop.events if e["type"] == "replanned"][0]["reason"] == "loop"


def test_replan_solo_una_vez_y_luego_para(tmp_path):
    async def chat(msgs, opts):
        return call("list_dir", path="mismo")
    loop = _loop(tmp_path, chat, max_rounds=20)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "loop" and len([e for e in loop.events if e["type"] == "replanned"]) == 1


def test_replan_mensaje_incluye_intentos_y_no_cuerpos(tmp_path):
    vistos = []

    async def chat(msgs, opts):
        vistos.append(msgs)
        return call("list_dir", path="mismo") if len(vistos) <= 3 else ModelReply("fin", [])
    loop = _loop(tmp_path, chat, max_rounds=10)
    run(loop.run([{"role": "user", "content": "x"}]))
    aviso = [m["content"] for m in vistos[-1] if m.get("role") == "user" and "solo una vez" in str(m.get("content"))]
    assert aviso and "list_dir" in aviso[0] and "Cambia de enfoque" in aviso[0]


def test_replan_no_se_usa_en_modo_plan_ni_cancelado(tmp_path):
    async def chat(msgs, opts):
        return call("list_dir", path="mismo")
    loop = _loop(tmp_path, chat, max_rounds=10, mode="plan")
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "loop" and not [e for e in loop.events if e["type"] == "replanned"]
    loop2 = _loop(tmp_path, chat, max_rounds=10)
    loop2.cancel.set()
    assert loop2._begin_replan("loop", "list_dir", 1) is False


def test_replan_sin_rondas_para_aprovecharlo_no_se_concede(tmp_path):
    async def chat(msgs, opts):
        return call("list_dir", path="mismo")
    loop = _loop(tmp_path, chat, max_rounds=3)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason in ("loop", "rounds") and not [e for e in loop.events if e["type"] == "replanned"]


def test_replan_en_fallos_seguidos_bloquea_la_herramienta_y_luego_para(tmp_path):
    from app.agent.tools import ToolError
    reg = ToolRegistry()

    async def rota(ctx, **a):
        raise ToolError("no funciona")
    reg.register(Tool("rota", "siempre falla", {"type": "object", "properties": {"q": {"type": "string"}}}, rota, read_only=True))
    n = {"i": 0}

    async def chat(msgs, opts):
        n["i"] += 1
        return call("rota", q=str(n["i"]))                         # argumentos distintos: solo salta el detector de fallos seguidos
    loop = _loop(tmp_path, chat, registry=reg, max_rounds=30)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "tool_failing"
    assert len([e for e in loop.events if e["type"] == "replanned"]) == 1
    assert any(e.get("result") == "bloqueada tras replanificar" for e in loop.events if e["type"] == "tool")
