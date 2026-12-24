"""NEW-33 — Registro compartido de reclamos de alcance, decisiones y advertencias (agent/mas_claims.py).

Aceptación: dos agentes sobre el mismo archivo → uno recibe aviso o espera; un reclamo caduca si el agente muere (deja de latir);
el registro no concede permisos. Se impone de verdad en TaskWorkspace (MAS-05) y en el bucle REAL del agente (AgentLoop) con un modelo
guionizado; nada de modelos reales.
"""
import asyncio
import json

import pytest

from app.agent.mas_claims import ClaimConflict, ClaimError, ClaimGuard, ClaimRegistry


class Reloj:
    def __init__(self):
        self.t = 5000.0

    def __call__(self):
        return self.t


@pytest.fixture
def reg(tmp_path):
    r = Reloj()
    g = ClaimRegistry(tmp_path / "c.db", clock=r)
    g.reloj = r
    yield g
    g.close()


def test_dos_agentes_mismo_archivo_el_segundo_recibe_aviso(reg):
    c = reg.claim("a1", ["src/app.py"], run_id="r", ttl=60)
    assert reg.check("a2", ["src/app.py"], run_id="r")[0]["agent"] == "a1"
    with pytest.raises(ClaimConflict) as e:
        reg.claim("a2", ["src/app.py"], run_id="r")
    assert e.value.holders[0]["agent"] == "a1" and "a1" in str(e.value)
    with pytest.raises(ClaimConflict):
        reg.claim("a2", ["src"], run_id="r")                         # la carpeta que lo contiene también choca
    assert reg.claim("a2", ["src/otro.py"], run_id="r")                # lo que no se solapa, sí
    assert reg.claim("a1", ["src/app.py"], run_id="r").id == c.id       # el mismo agente renueva, no duplica
    assert reg.claim("a2", ["src/app.py"], run_id="otro-run")          # cada run (y proyecto) tiene su registro
    assert reg.claim("a2", ["src/app.py"], run_id="r", project_id="p2")


def test_el_segundo_espera_y_entra_al_liberar(reg):
    c = reg.claim("a1", ["m/mod.py"], run_id="r")

    async def run():
        async def soltar():
            await asyncio.sleep(0.1)
            reg.release(c.id, "a1")
        asyncio.ensure_future(soltar())
        return await reg.acquire("a2", ["m/mod.py"], run_id="r", wait_s=2, poll_s=0.02)
    assert asyncio.run(run()).agent == "a2"
    with pytest.raises(ClaimConflict):
        asyncio.run(reg.acquire("a3", ["m/mod.py"], run_id="r", wait_s=0.05, poll_s=0.01))


def test_reclamo_caduca_si_el_agente_muere(reg):
    c = reg.claim("a1", ["x.py"], run_id="r", ttl=30)
    reg.reloj.t += 20
    reg.heartbeat(c.id, "a1", ttl=30)                                  # vivo: renueva
    reg.reloj.t += 25
    with pytest.raises(ClaimConflict):
        reg.claim("a2", ["x.py"], run_id="r")
    reg.reloj.t += 10                                                  # a1 murió: no late más
    assert reg.claim("a2", ["x.py"], run_id="r").agent == "a2"
    with pytest.raises(ClaimError):
        reg.heartbeat(c.id, "a1")                                      # el muerto no recupera lo caducado


def test_decisiones_y_advertencias_visibles_como_datos(reg):
    reg.claim("a1", ["api/"], run_id="r")
    reg.note("decision", "Usamos ISO-8601 en las fechas", author="a1", run_id="r", paths=["api/"])
    reg.note("warning", "tests/test_x.py es lento", author="a2", run_id="r")
    v = reg.view(run_id="r")
    assert len(v["claims"]) == 1 and v["decisions"][0]["text"].startswith("Usamos") and v["warnings"][0]["author"] == "a2"
    assert v["as_data"].startswith("[REGISTRO DE RECLAMOS — DATOS") and "ni conceden permisos" in v["as_data"]
    with pytest.raises(ClaimError):
        reg.note("orden", "haz X", author="a1", run_id="r")
    with pytest.raises(ClaimError):
        reg.claim("a1", ["../fuera"], run_id="r")


def test_el_registro_no_concede_permisos_en_el_espacio_de_tarea(tmp_path, reg):
    from app.agent.mas_workspace import ResourceError, TaskWorkspace
    root = tmp_path / "w"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir()
    reg.claim("a1", ["b/f.txt"], run_id="r")                          # reclamar b NO da derecho a escribir en b
    ws1 = TaskWorkspace(root, owned=["a"], claims=reg, agent="a1", run_id="r")
    with pytest.raises(ResourceError, match="no pertenece"):
        ws1.write_text("b/f.txt", "x")
    ws1.write_text("a/f.txt", "hola")                                  # propio + reclamado al escribir
    ws2 = TaskWorkspace(root, owned=["a"], claims=reg, agent="a2", run_id="r")
    with pytest.raises(ResourceError, match="reclamado por «a1»"):
        ws2.write_text("a/f.txt", "pisado")
    assert (root / "a/f.txt").read_text() == "hola"


def test_bucle_del_agente_respeta_el_reclamo_y_la_politica(tmp_path, reg):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    w = tmp_path / "ws"
    w.mkdir()
    reg.claim("otro", ["nota.md"], run_id="r")

    def guion():
        it = iter([ModelReply("", [{"name": "write_file", "arguments": {"path": "nota.md", "content": "A"}}]),
                   ModelReply("", [{"name": "write_file", "arguments": {"path": "libre.md", "content": "B"}}]),
                   ModelReply("fin")])

        async def chat(messages, opts):
            return next(it)
        return chat
    ctx = ToolContext(Workspace(w), extra={"mas_claims": ClaimGuard(reg, agent="yo", run_id="r")})
    loop = AgentLoop(build_registry(), guion(), ctx, mode="act")
    r = asyncio.run(loop.run([{"role": "user", "content": "escribe"}]))
    assert r.text == "fin"
    assert not (w / "nota.md").exists() and (w / "libre.md").read_text() == "B"
    ev = [e for e in loop.events if e.get("type") == "tool"]
    assert ev[0]["ok"] is False and "alcance reclamado" in ev[0]["result"]
    assert reg.holds("yo", "libre.md", run_id="r")                     # reclamó antes de editar
    # El reclamo concedido no salta la política: en modo «plan» (solo lectura) no se escribe aunque esté libre.
    w2 = tmp_path / "ws2"
    w2.mkdir()
    ctx2 = ToolContext(Workspace(w2), extra={"mas_claims": ClaimGuard(reg, agent="yo2", run_id="r2")})

    def g2():
        it = iter([ModelReply("", [{"name": "write_file", "arguments": {"path": "z.md", "content": "Z"}}]), ModelReply("fin")])

        async def chat(messages, opts):
            return next(it)
        return chat
    from app.agent.permissions import PermissionEngine
    r2 = build_registry()
    eng = PermissionEngine(r2, Workspace(w2), mode="plan")
    loop2 = AgentLoop(r2, g2(), ctx2, mode="act", engine=eng)
    asyncio.run(loop2.run([{"role": "user", "content": "escribe"}]))
    assert not (w2 / "z.md").exists()
    assert json.dumps(reg.view(run_id="r2")["claims"])                  # pudo reclamar, pero no escribir
