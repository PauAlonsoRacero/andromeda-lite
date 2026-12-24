"""CODE-05: la tarjeta de aprobación muestra destino y argumentos EXACTOS; lo mostrado = lo ejecutado; una vez / sesión / denegar y explicar."""
import asyncio

import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.permission_card import build_card
from app.agent.permissions import PermissionEngine, parse_rule
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "agente")
    return w


def eng(ws, mode="ask", rules=()):
    return PermissionEngine(default_registry(), ws, mode=mode, rules=[parse_rule(r) for r in rules])


def call(name, **a):
    return {"name": name, "arguments": a}


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


# ── tarjeta estructurada ────────────────────────────────────────────────────
def test_tarjeta_archivo_con_diff_completo_sin_truncar(ws):
    ws.write("a.txt", "viejo\n")
    nuevo = "".join(f"línea {i}\n" for i in range(3000))                    # muy por encima de cualquier recorte razonable
    e = eng(ws)
    c = build_card(e, "write_file", {"path": "a.txt", "content": nuevo}, "sobrescribe un archivo")
    assert c["kind"] == "file" and c["destination"]["value"] == "a.txt" and c["destination"]["inside_workspace"] is True
    assert c["diff"].count("\n") >= 3000 and "+línea 2999" in c["diff"] and "-viejo" in c["diff"]
    assert c["fingerprint"] == PermissionEngine.fingerprint("write_file", {"path": "a.txt", "content": nuevo})
    assert c["truncated"] is False


def test_tarjeta_comando_literal(ws):
    cmd = "python -c \"print('" + "x" * 5000 + "')\""
    c = build_card(eng(ws), "run_command", {"command": cmd}, "ejecutar un comando")
    assert c["kind"] == "command" and c["command"] == cmd and c["destination"]["kind"] == "command"


def test_tarjeta_url_destino_y_host(ws):
    c = build_card(eng(ws), "fetch_url", {"url": "https://example.org/a?b=1"}, "primera descarga")
    assert c["kind"] == "network" and c["destination"]["value"] == "https://example.org/a?b=1" and c["destination"]["host"] == "example.org"


def test_tarjeta_ruta_fuera_del_proyecto_se_marca(ws):
    c = build_card(eng(ws), "write_file", {"path": "../fuera.txt", "content": "x"}, "fuera del proyecto")
    assert c["destination"]["inside_workspace"] is False


def test_tarjeta_mueve_y_copia_muestran_origen_y_destino(ws):
    c = build_card(eng(ws), "move", {"src": "a.txt", "dst": "b.txt"}, "modifica")
    assert c["destination"]["value"] == "b.txt" and c["destination"]["source"] == "a.txt"


def test_tarjeta_argumentos_completos(ws):
    c = build_card(eng(ws), "delete", {"path": "a.txt"}, "borrado")
    assert c["args"] == {"path": "a.txt"} and c["risk"] in ("destructive", "modify")


# ── lo mostrado = lo ejecutado ──────────────────────────────────────────────
def test_verify_shown_detecta_discrepancia(ws):
    e = eng(ws)
    e.record_shown("write_file", {"path": "a.txt", "content": "x"}, "ask")
    assert e.verify_shown("write_file", {"path": "a.txt", "content": "x"}) is True
    assert e.verify_shown("write_file", {"path": "a.txt", "content": "OTRO"}) is False
    assert e.verify_shown("delete", {"path": "a.txt"}) is True               # nada mostrado de otra herramienta: no es discrepancia


def test_el_bucle_bloquea_si_los_argumentos_cambian_tras_aprobar(ws, monkeypatch):
    """Simula un cambio de argumentos entre la vista y la ejecución: la acción NO se ejecuta."""
    e = eng(ws)
    real = e.record_shown

    def alterado(name, args, decision):
        fp = real(name, args, decision)
        e.audit[-1]["shown"] = "0" * 16                                      # lo que se mostró ya no es lo que se va a ejecutar
        return fp
    monkeypatch.setattr(e, "record_shown", alterado)

    async def si(req):
        return True
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="x")]), ModelReply("fin"))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), engine=e, approver=si).run([{"role": "user", "content": "x"}]))
    assert not (ws.root / "a.txt").exists()
    assert any("discrepancia" in str(ev.get("result", "")).lower() for ev in r.events if ev["type"] == "tool")


def test_aprobacion_con_tarjeta_y_huella_igual_a_lo_ejecutado(ws):
    ws.write("a.txt", "viejo")

    async def si(req):
        return True
    e = eng(ws)
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="nuevo")]), ModelReply("fin"))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), engine=e, approver=si).run([{"role": "user", "content": "x"}]))
    ev = next(x for x in r.events if x["type"] == "approval")
    assert ev["card"]["kind"] == "file" and ev["card"]["fingerprint"] == e.audit[0]["shown"] == e.audit[0]["executed"]
    assert ws.read("a.txt") == "nuevo"


# ── opciones: una vez, sesión, denegar y explicar ───────────────────────────
def test_denegar_y_explicar_devuelve_el_motivo_al_modelo(ws):
    ws.write("a.txt", "viejo")

    async def no(req):
        req.extra["note"] = "no toques ese archivo, usa b.txt"
        return False
    visto = []

    async def chat(messages, opts):
        visto.append(messages)
        return ModelReply("", [call("write_file", path="a.txt", content="x")]) if len(visto) == 1 else ModelReply("fin")
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), engine=eng(ws), approver=no).run([{"role": "user", "content": "x"}]))
    assert ws.read("a.txt") == "viejo"
    assert "usa b.txt" in str(visto[1][-1]["content"])


def test_sesion_no_vuelve_a_preguntar_por_lo_mismo_pero_si_por_otra_cosa(ws):
    ws.write("a.txt", "v0")
    ws.write("b.txt", "v0")
    preguntas = []

    async def sesion(req):
        preguntas.append(req.args["path"])
        req.extra["scope"] = "session"
        return True
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="v1")]),
                 ModelReply("", [call("write_file", path="a.txt", content="v2")]),
                 ModelReply("", [call("write_file", path="b.txt", content="v1")]), ModelReply("fin"))
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), engine=eng(ws), approver=sesion).run([{"role": "user", "content": "x"}]))
    assert preguntas == ["a.txt", "b.txt"]                                  # a.txt la 2.ª vez ya estaba aprobado en la sesión; b.txt es otro destino
    assert ws.read("a.txt") == "v2" and ws.read("b.txt") == "v1"


def test_sesion_no_cubre_un_turno_contaminado(ws):
    e = eng(ws)
    e.session_allow("write_file", {"path": "a.txt", "content": "x"})
    e.taint("leyó contenido externo")
    ws.write("a.txt", "v0")
    assert e.session_covers("write_file", {"path": "a.txt", "content": "y"}) is False


def test_sesion_no_cubre_ejecutar_comandos_distintos(ws):
    e = eng(ws)
    e.session_allow("run_command", {"command": "ls -la"})
    assert e.session_covers("run_command", {"command": "ls -la"}) is True
    assert e.session_covers("run_command", {"command": "rm -rf x"}) is False


def test_http_approve_acepta_scope_y_nota():
    from app.agent.jobs import JobManager
    jm = JobManager()
    assert jm.approve("no-existe", "x", True, scope="session", note="n") is False


def test_approver_del_job_traslada_alcance_y_nota():
    from app.agent.jobs import Job, JobManager
    from app.agent.permissions import ApprovalRequest

    async def run():
        jm = JobManager()
        job = Job(id="j1")
        jm._jobs["j1"] = job
        req = ApprovalRequest(id="r1", tool="write_file", args={}, preview="", reason="", fingerprint="r1")
        t = asyncio.create_task(job.approver(req))
        await asyncio.sleep(0.01)
        assert jm.approve("j1", "r1", False, scope="session", note="mejor otra ruta")
        assert await t is False
        assert req.extra["note"] == "mejor otra ruta"
        req2 = ApprovalRequest(id="r2", tool="write_file", args={}, preview="", reason="", fingerprint="r2")
        t2 = asyncio.create_task(job.approver(req2))
        await asyncio.sleep(0.01)
        jm.approve("j1", "r2", True, scope="session")
        assert await t2 is True and req2.extra["scope"] == "session"
    asyncio.run(run())
