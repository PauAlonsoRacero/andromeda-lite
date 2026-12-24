"""NEW-25 — Congelar tareas repetidas en workflows tipados.

Aceptación: una tarea repetida con entradas distintas pasa de planificación completa a workflow con el MISMO resultado; un cambio de
esquema o de herramienta invalida el flujo; se miden tokens y tiempo antes/después, incluido el coste de aprenderlo. Además: el
número de usos es configurable, solo cuentan ejecuciones con éxito, congelar no concede permisos (misma aprobación por huella),
ramas paralelas, bucles acotados, plazos, historial y reejecución, versiones y vuelta atrás.
"""
import asyncio

import pytest

from _new25_planificar import SKILL, TOK_AGENT, TOK_PLAN, agente_falso, planificar, resumen


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    datos, ws_root = tmp_path / "datos", tmp_path / "ws"
    datos.mkdir()
    ws_root.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(datos))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws_root))
    monkeypatch.setenv("ANDROMEDA_GUARD", "0")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.eventlog import get_eventlog
    ws = Workspace(root=ws_root.resolve())
    for i in range(1, 6):
        ws.write(f"notas/n{i}.txt", f"fecha 2026-11-0{i}\nTITULO: reunion numero {i}\ncuerpo de la nota {i}\n")
    return {"datos": datos, "ws": ws, "reg": build_registry(), "ctx": ToolContext(workspace=ws), "log": get_eventlog(datos)}


def _planifica_n(e, n, *, desde=1):
    for i in range(desde, desde + n):
        planificar(e["reg"], e["ctx"], e["log"], f"s{i}", f"notas/n{i}.txt", f"resumenes/n{i}.md")
        assert e["ws"].read(f"resumenes/n{i}.md").startswith("RESUMEN: ")
    return n


def _cliente(monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.routes import workflows as rw
    monkeypatch.setattr(rw, "_agent_fn", lambda request, model: agente_falso if model else None)
    rw._SHOWN.clear()
    return TestClient(create_app())


# ── de planificación completa a workflow ─────────────────────────────────────────────────────────────────────────────────
def test_tarea_repetida_pasa_a_workflow_con_el_mismo_resultado_y_medido(entorno, monkeypatch):
    e = entorno
    _planifica_n(e, 3)
    assert e["ws"].read("resumenes/n2.md") == "RESUMEN: REUNION NUMERO 2"
    cl = _cliente(monkeypatch)
    r = cl.post("/api/workflows/propose", json={"skill": SKILL})
    assert r.status_code == 200, r.text
    wid, v = r.json()["workflow"], r.json()["version"]
    d = v["definition"]
    tipos = [(s["type"], s.get("tool")) for s in d["steps"]]
    assert tipos == [("tool", "read_file"), ("agent", None), ("tool", "write_file")]       # el resumen sigue siendo un paso de agente
    assert set(d["inputs"]["required"]) == {"s1_path", "s2_path"}                          # lo que cambia entre tareas = entradas tipadas
    assert d["inputs"]["properties"]["s1_path"]["type"] == "string"
    assert set(d["tools"]) == {"read_file", "write_file"} and v["status"] == "draft"
    # Sin validar no se ofrece
    assert cl.post(f"/api/workflows/{wid}/approve", json={"version": 1}).json()["error_key"] == "err.wf_not_validated"
    r = cl.post(f"/api/workflows/{wid}/validate", json={})
    assert r.status_code == 200 and r.json()["validation"]["checked"] == 3 and r.json()["validation"]["unverifiable"] == ["s2_content"]
    assert cl.post(f"/api/workflows/{wid}/approve", json={"version": 1}).status_code == 200
    # Entrada nueva: la planificación completa y el workflow dan el MISMO archivo
    planificar(e["reg"], e["ctx"], e["log"], "s-ref", "notas/n4.txt", "ref/n4.md")
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n4.txt", "s2_path": "resumenes/n4.md"}, "model": "m"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert e["ws"].read("resumenes/n4.md") == e["ws"].read("ref/n4.md") == resumen("TITULO: reunion numero 4")
    # Antes/después: 3 llamadas al modelo y 1350 tokens por tarea → 1 llamada y 140 tokens
    assert res["metrics"]["llm_calls"] == 1 and res["metrics"]["tool_calls"] == 2
    assert res["metrics"]["tokens_in"] + res["metrics"]["tokens_out"] == TOK_AGENT["tokens_in"] + TOK_AGENT["tokens_out"]
    rep = cl.get("/api/workflows/savings", params={"subject": f"workflow:{wid}"}).json()["subjects"][0]
    tk = rep["metrics"]["tokens"]
    assert tk["baseline_per_task"] == 3 * (TOK_PLAN["prompt_eval_count"] + TOK_PLAN["eval_count"])
    assert tk["reuse_per_task"] == 140 and tk["learning_cost"] == 0 and tk["quality"] == "measured"
    assert rep["metrics"]["ms"]["learning_cost"] > 0                 # aprender (proponer + validar) cuesta tiempo medido
    assert rep["metrics"]["energy_wh"]["quality"] == "unknown"       # sin medidor no se inventa


def test_numero_de_usos_configurable_y_solo_ejecuciones_con_exito(entorno, monkeypatch):
    e = entorno
    _planifica_n(e, 2)
    planificar(e["reg"], e["ctx"], e["log"], "s-mal", "notas/n3.txt", "resumenes/n3.md", falla=True)   # herramienta falla
    cl = _cliente(monkeypatch)
    r = cl.post("/api/workflows/propose", json={"skill": SKILL})
    assert r.status_code == 422 and r.json()["error_key"] == "err.wf_not_enough_runs"
    assert r.json()["runs"] == 3 and r.json()["successful"] == 2
    monkeypatch.setenv("ANDROMEDA_WORKFLOW_MIN_RUNS", "2")
    assert cl.post("/api/workflows/propose", json={"skill": SKILL}).status_code == 200
    assert cl.post("/api/workflows/propose", json={"skill": "otra-skill", "min_runs": 2}).status_code == 422
    assert cl.post("/api/workflows/propose", json={}).json()["error"] == "wf_skill_required"


def _activo(e, monkeypatch):
    _planifica_n(e, 3)
    cl = _cliente(monkeypatch)
    wid = cl.post("/api/workflows/propose", json={"skill": SKILL}).json()["workflow"]
    cl.post(f"/api/workflows/{wid}/validate", json={})
    cl.post(f"/api/workflows/{wid}/approve", json={"version": 1})
    return cl, wid


def test_cambio_de_herramienta_invalida_el_flujo(entorno, monkeypatch):
    cl, wid = _activo(entorno, monkeypatch)
    from app.agent.registry import build_registry
    from app.routes import workflows as rw

    def cambiado():
        reg = build_registry()
        t = reg.get("write_file")
        t.parameters = {**t.parameters, "properties": {**t.parameters["properties"], "modo": {"type": "string"}}}
        return reg
    monkeypatch.setattr(rw, "_registry", cambiado)
    wfl = next(w for w in cl.get("/api/workflows").json()["workflows"] if w["id"] == wid)
    assert wfl["valid"] is False and wfl["invalid_reasons"][0] == {"code": "tool_changed", "step": "", "detail": "write_file"}
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n5.txt", "s2_path": "x.md"}, "model": "m"})
    assert r.status_code == 409 and r.json()["error_key"] == "err.wf_invalid"
    assert not (entorno["ws"].root / "x.md").exists()

    def sin_herramienta():
        reg = build_registry()
        reg._tools.pop("read_file")
        return reg
    monkeypatch.setattr(rw, "_registry", sin_herramienta)
    assert cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "a", "s2_path": "b"}}).status_code == 409


def test_cambio_de_esquema_de_entrada_exige_nueva_validacion(entorno, monkeypatch):
    cl, wid = _activo(entorno, monkeypatch)
    d = cl.get(f"/api/workflows/{wid}").json()["versions"][0]["definition"]
    d2 = {**d, "inputs": {**d["inputs"], "properties": {**d["inputs"]["properties"], "s1_path": {"type": "integer"}}}}
    r = cl.put(f"/api/workflows/{wid}", json={"definition": d2})
    assert r.status_code == 200 and r.json()["version"]["version"] == 2 and r.json()["version"]["status"] == "draft"
    assert cl.post(f"/api/workflows/{wid}/approve", json={"version": 2}).status_code == 409      # sin validar: no se activa
    det = cl.get(f"/api/workflows/{wid}").json()
    assert det["active"] == 1                                                                    # lo aprobado no cambia
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n5.txt", "otra": 1, "s2_path": "y.md"}})
    assert r.status_code == 422 and r.json()["error_key"] == "err.wf_bad_inputs"
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n5.txt", "s2_path": "y.md"}})
    assert r.status_code == 409 and r.json()["error_key"] == "err.wf_model_required"            # el paso de agente necesita modelo
    assert cl.put(f"/api/workflows/{wid}", json={"definition": {**d, "id": "otro"}}).json()["error"] == "wf_id_mismatch"
    roto = {**d, "steps": [{"id": "s1", "type": "loop", "over": "{{inputs.s1_path}}", "steps": [{"id": "x", "type": "agent", "prompt": "p"}]}]}
    r = cl.put(f"/api/workflows/{wid}", json={"definition": roto})
    assert r.status_code == 422 and "loop_unbounded" in {p["code"] for p in r.json()["problems"]}


def test_congelar_no_concede_autoridad_aprobacion_por_huella(entorno, monkeypatch):
    cl, wid = _activo(entorno, monkeypatch)
    entorno["ws"].write("resumenes/existe.md", "viejo")
    ins = {"s1_path": "notas/n5.txt", "s2_path": "resumenes/existe.md"}
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": ins, "model": "m"})
    assert r.status_code == 409 and r.json()["error_key"] == "err.wf_needs_approval"              # sobrescribir pide confirmación
    p = r.json()["pending"][0]
    assert p["tool"] == "write_file" and p["args"]["content"] == "RESUMEN: REUNION NUMERO 5" and "viejo" in p["preview"]
    assert entorno["ws"].read("resumenes/existe.md") == "viejo"
    falsa = "0" * 16
    assert cl.post(f"/api/workflows/{wid}/run", json={"inputs": ins, "model": "m", "approvals": [falsa]}).status_code == 409
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": ins, "model": "m", "approvals": [p["fingerprint"]]})
    assert r.status_code == 200 and entorno["ws"].read("resumenes/existe.md") == "RESUMEN: REUNION NUMERO 5"
    # Una ruta fuera de la carpeta de trabajo se deniega igual que al agente
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n5.txt", "s2_path": "/etc/x.md"}, "model": "m"})
    assert r.status_code == 422 and r.json()["status"] == "denied"


def test_historial_reejecucion_y_vuelta_atras(entorno, monkeypatch):
    cl, wid = _activo(entorno, monkeypatch)
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"s1_path": "notas/n5.txt", "s2_path": "h/n5.md"}, "model": "m"})
    rid = r.json()["run_id"]
    runs = cl.get(f"/api/workflows/{wid}/runs").json()["runs"]
    assert runs[-1]["run_id"] == rid and runs[-1]["inputs"]["s1_path"] == "notas/n5.txt" and runs[-1]["status"] == "done"
    (entorno["ws"].root / "h" / "n5.md").unlink()
    r = cl.post(f"/api/workflows/{wid}/runs/{rid}/rerun", json={"model": "m"})
    assert r.status_code == 200 and entorno["ws"].read("h/n5.md") == "RESUMEN: REUNION NUMERO 5"
    assert cl.post(f"/api/workflows/{wid}/runs/nada/rerun", json={}).status_code == 404
    # v2 validada y activada; volver a v1 (ya aprobada) sin perder nada
    d = cl.get(f"/api/workflows/{wid}").json()["versions"][0]["definition"]
    d2 = {**d, "name": "otra", "steps": d["steps"][:2] + [{**d["steps"][2], "timeout_s": 30}]}
    cl.put(f"/api/workflows/{wid}", json={"definition": d2})
    assert cl.post(f"/api/workflows/{wid}/validate", json={"version": 2}).status_code == 200
    assert cl.post(f"/api/workflows/{wid}/approve", json={"version": 2}).status_code == 200
    assert cl.post(f"/api/workflows/{wid}/rollback", json={"version": 1}).status_code == 200
    det = cl.get(f"/api/workflows/{wid}").json()
    assert det["active"] == 1 and [v["status"] for v in det["versions"]] == ["active", "retired"]
    cl.put(f"/api/workflows/{wid}", json={"definition": {**d, "name": "tercera"}})
    assert cl.post(f"/api/workflows/{wid}/rollback", json={"version": 3}).json()["error"] == "wf_never_approved"
    assert cl.post(f"/api/workflows/{wid}/reject", json={"version": 3}).status_code == 200
    assert cl.post(f"/api/workflows/{wid}/reject", json={"version": 1}).status_code == 409


# ── motor: ramas paralelas, bucles acotados, plazos, condiciones, aprobaciones ─────────────────────────────────────────────
def _def(steps, inputs=None, result=None):
    from app.skills import workflows as wf
    return {"format": wf.FORMAT, "id": "t", "name": "t", "inputs": inputs or {"type": "object", "properties": {}},
            "outputs": {}, "steps": steps, "result": result or {}, "tools": {}}


def test_motor_paralelo_bucle_plazo_condicion_y_aprobacion(entorno):
    from app.skills import workflows as wf
    e = entorno
    reg = e["reg"]
    llamadas = []

    async def lento(prompt, timeout):
        llamadas.append(prompt)
        if "lento" in prompt:
            await asyncio.sleep(2)
        return {"text": prompt.upper(), "tokens_in": 1, "tokens_out": 1}
    ins = {"type": "object", "properties": {"files": {"type": "array"}, "modo": {"type": "string"}}, "required": ["files"]}
    d = _def([
        {"id": "p", "type": "parallel", "branches": [[{"id": "a", "type": "agent", "prompt": "uno"}], [{"id": "b", "type": "agent", "prompt": "dos"}]]},
        {"id": "l", "type": "loop", "over": "{{inputs.files}}", "as": "f", "max_iter": 3,
         "steps": [{"id": "r", "type": "tool", "tool": "read_file", "args": {"path": "{{f}}"}}]},
        {"id": "c", "type": "condition", "if": {"left": "{{inputs.modo}}", "op": "eq", "right": "largo"},
         "then": [{"id": "x", "type": "agent", "prompt": "largo {{steps.a}}"}], "else": [{"id": "y", "type": "agent", "prompt": "corto"}]},
    ], ins, {"p": "{{steps.p}}", "n": "{{steps.l}}"})
    d["tools"] = wf.freeze_tools(d, reg)
    r = asyncio.run(wf.execute(d, {"files": ["notas/n1.txt", "notas/n2.txt"], "modo": "largo"}, registry=reg, ctx=e["ctx"], agent=lento))
    assert r["status"] == "done", r
    assert r["outputs"]["p"] == ["UNO", "DOS"] and len(r["outputs"]["n"]) == 2 and "TITULO: reunion numero 2" in r["outputs"]["n"][1]
    assert "largo UNO" in llamadas and "corto" not in llamadas
    # Bucle acotado: más elementos que max_iter → falla sin ejecutar
    r = asyncio.run(wf.execute(d, {"files": ["a"] * 4}, registry=reg, ctx=e["ctx"], agent=lento))
    assert r["status"] == "failed" and r["error"]["error"] == "loop_limit"
    # Plazo por paso
    d2 = _def([{"id": "z", "type": "agent", "prompt": "lento", "timeout_s": 0.2}])
    r = asyncio.run(wf.execute(d2, {}, registry=reg, ctx=e["ctx"], agent=lento))
    assert r["status"] == "failed" and r["error"] == {"step": "z", "error": "timeout"}
    # Paso de aprobación explícito: pide una ficha y solo con ella continúa
    d3 = _def([{"id": "ok", "type": "approval", "message": "¿Enviar?"}, {"id": "w", "type": "agent", "prompt": "fin"}])
    r = asyncio.run(wf.execute(d3, {}, registry=reg, ctx=e["ctx"], agent=lento))
    assert r["status"] == "needs_approval" and r["pending"][0]["kind"] == "approval"
    r = asyncio.run(wf.execute(d3, {}, registry=reg, ctx=e["ctx"], agent=lento, approvals={r["pending"][0]["fingerprint"]}))
    assert r["status"] == "done"


def test_validacion_estructural(entorno):
    from app.skills import workflows as wf
    reg = entorno["reg"]
    malo = _def([{"id": "a", "type": "magia"}, {"id": "a", "type": "agent", "prompt": "x {{steps.nada}}"},
                 {"id": "l", "type": "loop", "over": "{{inputs.q}}", "max_iter": 999, "steps": [{"id": "t", "type": "tool", "tool": "no_existe"}]},
                 {"id": "p", "type": "parallel", "branches": [[{"id": "u", "type": "agent", "prompt": "u"}]]},
                 {"id": "k", "type": "condition", "if": {"op": "raro"}}, {"id": "w", "type": "agent", "prompt": "w", "timeout_s": 9999}])
    codes = {p["code"] for p in wf.validate(malo, reg)}
    assert {"unknown_type", "dup_id", "bad_ref", "loop_unbounded", "unknown_tool", "bad_branches", "bad_condition", "bad_timeout"} <= codes
    assert wf.validate({"format": "otro"}, reg)[0]["code"] == "bad_format"
    assert wf.validate_value({"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}, {"a": "1"}) == ["«a» debe ser integer"]
