"""NEW-52 — Constructor visual de workflows (sobre NEW-25, mismo formato y mismo motor).

Aceptación: un flujo creado visualmente se ejecuta igual que su definición textual; la simulación no realiza efectos; los cambios
quedan versionados. El flujo «visual» lo construye la lógica REAL del editor (frontend/src/services/workflows.js) ejecutada con node.
"""
import asyncio
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
TEXTO = json.loads((RAIZ / "tests" / "fixtures" / "new52_flujo_texto.json").read_text(encoding="utf-8"))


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
    ws = Workspace(root=ws_root.resolve())
    ws.write("notas/a.txt", "TITULO: reunion de equipo\nmas texto\n")
    return {"ws": ws, "reg": build_registry(), "ctx": ToolContext(workspace=ws), "datos": datos}


def _visual() -> dict:
    if shutil.which("node") is None:
        pytest.skip("sin node")
    src = "import('./test/fixtures/new52_visual.mjs').then(m => console.log(JSON.stringify(m.construirVisual())))"
    r = subprocess.run(["node", "--input-type=module", "-e", src], cwd=RAIZ / "frontend", capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


async def _agente(prompt, timeout):
    from _new25_planificar import resumen
    return {"text": resumen(prompt), "tokens_in": 10, "tokens_out": 5}


def _sin_tiempos(r):
    r = copy.deepcopy(r)
    r["metrics"].pop("ms", None)
    for e in r["trace"]:
        e.pop("ms", None)
    (r.get("checkpoint") or {}).pop("inputs_hash", None)      # el punto de control hashea las entradas, y aquí cada ejecución usa un `destino` distinto
    return r


def test_flujo_visual_se_ejecuta_igual_que_el_textual(entorno):
    from app.skills import workflows as wf
    e = entorno
    vis = _visual()
    assert vis == TEXTO and wf.digest(vis) == wf.digest(TEXTO)
    resultados = []
    for i, d in enumerate((copy.deepcopy(TEXTO), vis)):
        d["tools"] = wf.freeze_tools(d, e["reg"])
        assert wf.validate(d, e["reg"]) == []
        r = asyncio.run(wf.execute(d, {"nota": "notas/a.txt", "destino": f"out/{i}.md", "urgente": False}, registry=e["reg"], ctx=e["ctx"],
                                   agent=_agente))
        assert r["status"] == "done", r
        r2 = asyncio.run(wf.execute(d, {"nota": "notas/a.txt", "destino": f"out/u{i}.md", "urgente": True}, registry=e["reg"],
                                    ctx=e["ctx"], agent=_agente))
        assert r2["status"] == "needs_approval" and r2["pending"][0]["kind"] == "approval"     # la aprobación del nodo se respeta
        resultados.append((r, r2))
    (a, au), (b, bu) = resultados
    assert e["ws"].read("out/0.md") == e["ws"].read("out/1.md") == "RESUMEN: REUNION DE EQUIPO"
    for x in (a, b):
        x["trace"][-1]["args"]["path"] = "out/N.md"
        if x.get("checkpoint"):                                  # los pasos guardados citan el destino de cada ejecución
            x["checkpoint"] = json.loads(re.sub(r"out(?:/|\\\\)[01]\.md", "out/N.md", json.dumps(x["checkpoint"])))
    assert _sin_tiempos(a) == _sin_tiempos(b)
    assert au["pending"][0]["fingerprint"] == bu["pending"][0]["fingerprint"]


def test_simulacion_sin_efectos(entorno, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.agent.tools import ToolRegistry
    e = entorno
    e["ws"].write("importante.txt", "no tocar")
    antes = sorted((p.relative_to(e["ws"].root).as_posix(), p.read_bytes()) for p in e["ws"].root.rglob("*") if p.is_file())

    def prohibido(*a, **k):
        raise AssertionError("la simulación ejecutó una herramienta")
    monkeypatch.setattr(ToolRegistry, "call", prohibido)
    d = {**TEXTO, "steps": TEXTO["steps"] + [{"id": "t3", "type": "tool", "tool": "delete", "args": {"path": "importante.txt"}},
                                             {"id": "l1", "type": "loop", "over": "{{steps.t1}}", "max_iter": 3,
                                              "steps": [{"id": "t4", "type": "tool", "tool": "write_file", "args": {"path": "x.txt", "content": "{{item}}"}}]}]}
    cl = TestClient(create_app())
    r = cl.post("/api/workflows/simulate", json={"definition": d, "inputs": {"nota": "notas/a.txt", "destino": "importante.txt", "urgente": True}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["status"] == "done" and res["dry_run"] is True and res["metrics"]["tool_calls"] == 0 and res["metrics"]["llm_calls"] == 0
    assert all(x.get("simulated") for x in res["trace"] if x["type"] in ("tool", "agent"))
    assert {x["tool"] for x in res["trace"] if x["type"] == "tool"} == {"read_file", "write_file", "delete"}
    assert next(x for x in res["trace"] if x.get("tool") == "delete")["decision"] == "ask"      # enseña lo que se preguntaría
    despues = sorted((p.relative_to(e["ws"].root).as_posix(), p.read_bytes()) for p in e["ws"].root.rglob("*") if p.is_file())
    assert despues == antes
    assert not (e["datos"] / "workflows").exists()                         # ni siquiera se guarda nada
    assert cl.post("/api/workflows/simulate", json={"id": "nada"}).status_code == 404
    r = cl.post("/api/workflows/simulate", json={"definition": TEXTO, "inputs": {}})
    assert r.json()["status"] == "bad_inputs"


def test_cambios_del_editor_quedan_versionados_y_se_ejecutan(entorno, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    from app.routes import workflows as rw
    monkeypatch.setattr(rw, "_agent_fn", lambda request, model: _agente if model else None)
    cl = TestClient(create_app())
    vis = _visual()
    r = cl.post("/api/workflows/check", json={"definition": vis})
    assert r.json()["ok"] is True and set(r.json()["frozen_tools"]) == {"read_file", "write_file"}
    malo = {**vis, "steps": vis["steps"] + [{"id": "l9", "type": "loop", "over": "{{inputs.nota}}", "max_iter": 0, "steps": []}]}
    assert {p["code"] for p in cl.post("/api/workflows/check", json={"definition": malo}).json()["problems"]} >= {"loop_unbounded", "missing_field"}
    wid = vis["id"]
    v1 = cl.put(f"/api/workflows/{wid}", json={"definition": vis, "origin": "editor"}).json()["version"]
    assert v1["version"] == 1 and v1["origin"] == "editor" and v1["definition"]["tools"]
    assert cl.put(f"/api/workflows/{wid}", json={"definition": vis}).json()["version"]["version"] == 1      # sin cambios, sin versión
    vis2 = {**vis, "steps": [*vis["steps"][:2], {**vis["steps"][2], "prompt": "Resume:\n{{steps.t1}}"}, vis["steps"][3]]}
    assert cl.put(f"/api/workflows/{wid}", json={"definition": vis2}).json()["version"]["version"] == 2
    det = cl.get(f"/api/workflows/{wid}").json()
    assert [v["version"] for v in det["versions"]] == [1, 2] and det["versions"][0]["definition"]["steps"][2]["prompt"].startswith("Resume en")
    # Sin ejecuciones reales: se valida por simulación y lo activa una persona
    r = cl.post(f"/api/workflows/{wid}/validate", json={"version": 2, "inputs": {"nota": "notas/a.txt", "destino": "o.md"}})
    assert r.status_code == 200 and r.json()["validation"]["reason"] == "no_runs_editor", r.text
    assert cl.post(f"/api/workflows/{wid}/approve", json={"version": 2}).status_code == 200
    r = cl.post(f"/api/workflows/{wid}/run", json={"inputs": {"nota": "notas/a.txt", "destino": "o.md"}, "model": "m"})
    assert r.status_code == 200 and r.json()["outputs"] == {"resumen": "RESUMEN: REUNION DE EQUIPO"}
    assert entorno["ws"].read("o.md") == "RESUMEN: REUNION DE EQUIPO"


def test_textos_y_errores_traducidos_en_los_seis_idiomas():
    """Toda clave de error que devuelven las rutas nuevas y todo texto del editor existe en es/en/ca/fr/de/zh."""
    import re
    from app.routes import learning as rl
    from app.routes import workflows as rw
    claves = set()
    for mod in (rw, rl):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        for code in re.findall(r'_err\("([a-z_]+)"', src) + re.findall(r'"(wf_[a-z_]+|learn_[a-z_]+)"', src):
            if code != "wf_":
                claves.add("err." + mod._GRUPO.get(code, code))
    from app.skills import learning_git, workflows
    for mod, grupo in ((learning_git, rl._GRUPO), (workflows, rw._GRUPO)):
        src = Path(mod.__file__).read_text(encoding="utf-8")
        if mod is workflows:                                   # solo `propose` deja salir su WorkflowError hasta la ruta
            src = src[src.index("def propose("):src.index("async def validate_against_runs")]
        for code in re.findall(r'(?:LearningError|WorkflowError)\("([a-z_]+)"', src):
            pre = code if code.startswith("learn_") or mod is learning_git else "wf_" + code
            claves.add("err." + grupo.get(pre, pre))
    from app.skills import workflow_store
    for code in re.findall(r'StoreError\("([a-z_]+)"', Path(workflow_store.__file__).read_text(encoding="utf-8")):
        claves.add("err." + rw._GRUPO.get(code, code))
    claves.discard("err.not_found")
    jsx = (RAIZ / "frontend/src/components/WorkflowBuilder.jsx").read_text(encoding="utf-8")
    claves |= set(re.findall(r"t\('(wf\.[a-z_]+)'\)", jsx))
    claves |= {f"wf.t_{x}" for x in ("tool", "agent", "condition", "approval", "loop", "parallel")}
    claves |= {f"wf.st_{x}" for x in ("draft", "validated", "active", "retired", "rejected")}
    claves |= {f"wf.adv_{x}" for x in ("promote", "do_not_promote", "not_amortized_yet", "insufficient_data")}
    claves |= {f"wf.q_{x}" for x in ("measured", "estimated", "unknown")} | {"err.not_found", "err.bad_json", "err.no_connection"}
    faltan = {}
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        src = (RAIZ / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        f = sorted(k for k in claves if f"'{k}'" not in src)
        if f:
            faltan[lang] = f
    assert faltan == {}
