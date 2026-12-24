"""NEW-53 — Personas y perfiles de agente.

Aceptación: cambiar de perfil cambia herramientas y estilo; un perfil no puede usar una herramienta denegada por la política;
el perfil queda en la traza. Además: versionado (editar crea versión nueva y la selección fija su versión), selección por
conversación o proyecto (la conversación manda), presupuesto que solo recorta y ruta HTTP real del agente.
"""
import time

import pytest

from app.agent import personas as ps
from app.agent.loop import ModelReply


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    (tmp_path / "datos").mkdir()
    return tmp_path / "datos"


def test_perfiles_integrados_y_versionado(datos):
    st = ps.PersonaStore(datos)
    ids = {p["id"] for p in st.list()}
    assert {"revisor", "redactor", "investigador"} <= ids
    p = st.create({"name": "Breve", "instructions": "Responde en tres frases.", "tools": ["read_file", "list_dir"],
                   "budget": {"rounds": 4}})
    assert p["version"] == 1
    p2 = st.update(p["id"], {"instructions": "Responde en dos frases."})
    assert p2["version"] == 2 and st.get(p["id"], 1)["instructions"] == "Responde en tres frases."
    with pytest.raises(ValueError):
        st.update("revisor", {"instructions": "x"})            # los integrados no se editan: se copian
    with pytest.raises(ValueError):
        st.create({"name": "Malo", "tools": ["no_existe!"]})


def test_seleccion_por_conversacion_y_proyecto_fija_version(datos):
    st = ps.PersonaStore(datos)
    p = st.create({"name": "Doc", "instructions": "Usa títulos.", "tools": ["read_file"]})
    st.bind("project", "alfa", p["id"])
    assert ps.resolve(datos, conv="c1", project="alfa")["id"] == p["id"]
    st.update(p["id"], {"instructions": "Usa listas."})
    r = ps.resolve(datos, conv="c1", project="alfa")
    assert r["version"] == 1 and r["instructions"] == "Usa títulos."        # la selección fija su versión
    st.bind("conv", "c1", "revisor")
    assert ps.resolve(datos, conv="c1", project="alfa")["id"] == "revisor"  # la conversación manda
    st.bind("conv", "c1", None)
    assert ps.resolve(datos, conv="c1", project="alfa")["id"] == p["id"]
    assert ps.resolve(datos, conv="c9", project="") is None


def test_perfil_solo_restringe():
    revisor = ps.builtin("revisor")
    plan = ps.apply(revisor, only_tools=None, max_rounds=25, available={"read_file", "write_file", "search_files", "run_command"})
    assert plan["only_tools"] == {"read_file", "search_files"} and "write_file" not in plan["only_tools"]
    assert plan["max_rounds"] <= 25 and plan["system"].startswith("PERFIL «Revisor» v1")
    # si la sesión ya restringía (perfil de tarea), la persona no amplía: intersección
    plan = ps.apply(revisor, only_tools={"write_file"}, max_rounds=3, available={"read_file", "list_dir", "write_file"})
    assert plan["only_tools"] == set() and plan["max_rounds"] == 3


def _cliente(tmp_path, monkeypatch, replies):
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    (tmp_path / "ws").mkdir(exist_ok=True)
    (tmp_path / "ws" / "a.txt").write_text("hola", encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    it = iter(replies)
    vistos = []

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            vistos.append({"messages": messages, "tools": [t.get("function", t).get("name") for t in (opts or {}).get("tools") or []]})
            return next(it, ModelReply("hecho"))
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    ar._METERS.clear()
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app()), vistos


def _correr(c, texto, **extra):
    jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": texto}], "model": "m", "conv_id": "t1", **extra}).json()["job_id"]
    end = time.time() + 10
    while time.time() < end:
        p = c.get(f"/api/agent/jobs/{jid}").json()
        if p["status"] in ("done", "error", "cancelled"):
            return p
        time.sleep(0.05)
    raise AssertionError("el trabajo no terminó")


def _sistema(v):
    return "\n".join(m["content"] for m in v["messages"] if m["role"] == "system")


def test_ruta_real_cambia_herramientas_estilo_y_queda_en_la_traza(tmp_path, monkeypatch):
    c, vistos = _cliente(tmp_path, monkeypatch, [ModelReply("ok"), ModelReply("ok")])
    with c:
        r = c.put("/api/personas/bind", json={"kind": "conv", "ref": "t1", "persona": "revisor"})
        assert r.status_code == 200, r.text
        p = _correr(c, "revisa a.txt")
        assert p["status"] == "done"
        ev = next(e for e in p["events"] if e.get("type") == "persona")
        assert ev["id"] == "revisor" and ev["version"] == 1 and ev["fp"]
        assert "write_file" not in ev["tools"] and "read_file" in ev["tools"]
        assert set(vistos[-1]["tools"]) - {"find_tools"} <= set(ps.builtin("revisor")["tools"]) and "write_file" not in vistos[-1]["tools"]
        s1 = _sistema(vistos[-1])
        assert "PERFIL «Revisor» v1" in s1
        c.put("/api/personas/bind", json={"kind": "conv", "ref": "t1", "persona": "redactor"})
        p = _correr(c, "redacta algo")
        assert "write_file" in vistos[-1]["tools"]
        s2 = _sistema(vistos[-1])
        assert "PERFIL «Redactor» v1" in s2 and "Revisor" not in s2
        ev = next(e for e in p["events"] if e.get("type") == "persona")
        assert ev["id"] == "redactor" and "write_file" in ev["tools"]
        # en el registro de eventos (traza) también
        from app.eventlog.store import get_eventlog
        log = get_eventlog(tmp_path / "datos")
        log.flush()
        trazas = [e["payload"] for e in log.scan(("state_change",)) if (e.get("payload") or {}).get("what") == "persona"]
        assert [t["id"] for t in trazas][-2:] == ["revisor", "redactor"] and all(t["version"] == 1 for t in trazas)


def test_ruta_real_la_politica_manda_sobre_el_perfil(tmp_path, monkeypatch):
    llamadas = [ModelReply("", [{"name": "write_file", "arguments": {"path": "b.txt", "content": "x"}}]), ModelReply("fin")]
    c, vistos = _cliente(tmp_path, monkeypatch, llamadas)
    with c:
        st = ps.PersonaStore(tmp_path / "datos")
        p = st.create({"name": "Escritor", "instructions": "Escribe.", "tools": ["write_file", "read_file"]})
        c.put("/api/personas/bind", json={"kind": "conv", "ref": "t1", "persona": p["id"]})
        r = _correr(c, "escribe b.txt", rules=["block:write_file"], permission_mode="accept_edits")
        assert not (tmp_path / "ws" / "b.txt").exists()                   # el perfil la permite, la política la bloquea
        assert r["status"] == "done"
        t = next(e for e in r["events"] if e.get("type") == "tool" and e.get("name") == "write_file")
        assert t["ok"] is False and ("denegado" in t["result"] or "no disponible en esta tarea" in t["result"])   # CC-33: un block de nombre desnudo retira la herramienta del contexto
        assert c.put("/api/personas/bind", json={"kind": "conv", "ref": "t1", "persona": "nope"}).json()["error_key"] == "err.not_found"


def test_rutas_http_de_perfiles(tmp_path, monkeypatch):
    c, _ = _cliente(tmp_path, monkeypatch, [])
    with c:
        assert {"revisor", "redactor", "investigador"} <= {p["id"] for p in c.get("/api/personas").json()["personas"]}
        p = c.post("/api/personas", json={"name": "Corto", "instructions": "Breve.", "tools": ["read_file"]}).json()
        assert c.post("/api/personas", json={"name": ""}).json()["error_key"] == "err.invalid_request"
        v2 = c.put(f"/api/personas/{p['id']}", json={"instructions": "Muy breve."}).json()
        assert v2["version"] == 2
        assert c.get(f"/api/personas/{p['id']}", params={"version": 1}).json()["instructions"] == "Breve."
        assert c.put("/api/personas/revisor", json={"name": "x"}).json()["error_key"] == "err.persona_builtin"
        assert c.get("/api/personas/nope").json()["error_key"] == "err.not_found"
        assert c.delete(f"/api/personas/{p['id']}").json()["deleted"] is True
        assert c.delete(f"/api/personas/{p['id']}").json()["error_key"] == "err.not_found"
