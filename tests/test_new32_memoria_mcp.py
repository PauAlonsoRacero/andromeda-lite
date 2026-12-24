"""NEW-32 — Exponer la memoria como servidor MCP.

Aceptación: un cliente autorizado consulta un proyecto; otro cliente no lo ve; revocar el cliente corta el acceso; el modo
incógnito no es accesible. Además: estados NEW-22, límite de resultados, auditoría sin texto de la consulta, escritura solo
como propuesta pendiente, y el servidor stdio del CLI usa el token del cliente.
"""
import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as cl:
        s = cl.app.state.memory_store
        asyncio.run(s.add_fact("El proyecto Alfa usa PostgreSQL 16", decide=False, scope="project:alfa"))
        asyncio.run(s.add_fact("El proyecto Beta se entrega en marzo", decide=False, scope="project:beta"))
        asyncio.run(s.add_fact("Prefiere respuestas cortas", decide=False))
        yield cl


def _nuevo(c, **kw):
    r = c.post("/api/memory-mcp/clients", json={"name": kw.pop("name", "editor"), **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _q(c, token, q, project=None, k=None):
    body = {"query": q, **({"project": project} if project else {}), **({"limit": k} if k else {})}
    return c.post("/api/memory-mcp/query", json=body, headers={"X-Andromeda-Mcp-Client": token} if token else {})


def test_cliente_autorizado_ve_su_proyecto_y_otro_no(c):
    a = _nuevo(c, name="editor", projects=["alfa"])
    b = _nuevo(c, name="otro", projects=["beta"])
    assert "token" in a and len(a["token"]) >= 32 and a["client"]["id"]
    r = _q(c, a["token"], "PostgreSQL", "alfa")
    assert r.status_code == 200 and r.json()["status"] == "found"
    assert [x["content"] for x in r.json()["results"]] == ["El proyecto Alfa usa PostgreSQL 16"]
    # el otro cliente no puede pedir alfa: 403 sin contenido
    r = _q(c, b["token"], "PostgreSQL", "alfa")
    assert r.status_code == 403 and r.json()["error_key"] == "err.mcp_scope_denied" and "PostgreSQL" not in r.text
    # en su propio proyecto, lo de alfa no aparece (no_match completo, no «desconocido»)
    r = _q(c, b["token"], "PostgreSQL", "beta")
    assert r.json()["status"] == "no_match" and r.json()["results"] == []
    # sin global autorizado tampoco ve lo global
    r = _q(c, a["token"], "respuestas cortas", "alfa")
    assert r.json()["results"] == []
    g = _nuevo(c, name="global", projects=["alfa"], include_global=True)
    assert [x["content"] for x in _q(c, g["token"], "respuestas cortas", "alfa").json()["results"]] == ["Prefiere respuestas cortas"]
    # la lista no expone tokens
    assert "token" not in json.dumps(c.get("/api/memory-mcp/clients").json()["clients"][0])


def test_revocar_corta_el_acceso_y_token_falso(c):
    a = _nuevo(c, projects=["alfa"])
    assert _q(c, a["token"], "PostgreSQL", "alfa").status_code == 200
    assert c.delete(f"/api/memory-mcp/clients/{a['client']['id']}").json()["revoked"] is True
    r = _q(c, a["token"], "PostgreSQL", "alfa")
    assert r.status_code == 401 and r.json()["error_key"] == "err.mcp_client_unauthorized" and r.json()["status"] == "unavailable"
    assert _q(c, "x" * 40, "PostgreSQL", "alfa").status_code == 401
    assert _q(c, None, "PostgreSQL", "alfa").status_code == 401


def test_incognito_no_es_accesible(c):
    a = _nuevo(c, projects=["alfa"], include_global=True)
    # una conversación en incógnito no se guarda: ni la memoria ni el historial la contienen
    cs = c.app.state.chat_store
    cs.upsert_conversation({"id": "inc1", "incognito": True, "project_id": "alfa",
                            "messages": [{"role": "user", "content": "clave zafiro-777"}]})
    assert cs.get("inc1") is None
    r = _q(c, a["token"], "zafiro-777", "alfa")
    assert r.json()["status"] == "no_match"
    # y una consulta marcada como incógnito no se hace (skipped), ni se audita su contenido
    r = c.post("/api/memory-mcp/query", json={"query": "PostgreSQL", "project": "alfa", "incognito": True},
               headers={"X-Andromeda-Mcp-Client": a["token"]})
    assert r.json()["status"] == "skipped" and r.json()["reason_code"] == "incognito" and r.json()["results"] == []


def test_limite_estados_y_auditoria(c):
    s = c.app.state.memory_store
    for i in range(6):
        asyncio.run(s.add_fact(f"Alfa nota de despliegue {i}", decide=False, scope="project:alfa"))
    a = _nuevo(c, projects=["alfa"], max_results=3)
    r = _q(c, a["token"], "despliegue", "alfa", k=20).json()
    assert len(r["results"]) == 3 and r["status"] == "found"
    assert _q(c, a["token"], " ", "alfa").json()["status"] == "skipped"
    s.degraded = True
    assert _q(c, a["token"], "despliegue", "alfa").json()["status"] == "unavailable"
    s.degraded = False
    log = c.get("/api/memory-mcp/audit").json()["entries"]
    assert len(log) >= 3 and {e["client"] for e in log} == {a["client"]["id"]}
    assert all("despliegue" not in json.dumps(e) for e in log) and all(e["query_ref"].startswith("q_") for e in log)
    assert {"found", "skipped", "unavailable"} <= {e["status"] for e in log}


def test_escritura_solo_como_propuesta_aprobada(c):
    a = _nuevo(c, projects=["alfa"], include_global=True)
    r = c.post("/api/memory-mcp/propose", json={"text": "Usa tabuladores"}, headers={"X-Andromeda-Mcp-Client": a["token"]})
    assert r.status_code == 403 and r.json()["error_key"] == "err.mcp_scope_denied"
    p = _nuevo(c, name="propone", include_global=True, can_propose=True)
    r = c.post("/api/memory-mcp/propose", json={"text": "Usa tabuladores"}, headers={"X-Andromeda-Mcp-Client": p["token"]})
    assert r.status_code == 200 and r.json()["pending"] is True
    pend = c.get("/api/memory/pending").json()["items"]
    assert [x["text"] for x in pend] == ["Usa tabuladores"] and pend[0]["source"].startswith("mcp:")
    # no está en la memoria hasta que la persona lo apruebe
    assert _q(c, p["token"], "tabuladores").json()["status"] == "no_match"


def test_cli_stdio_usa_el_token_y_no_expone_herramientas_sin_ambito(monkeypatch):
    spec = importlib.util.spec_from_file_location("andromeda_cli_new32", ROOT / "cli" / "andromeda_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    vistos = []

    def post(url, data, timeout=15):
        vistos.append((url, data, dict(cli._EXTRA_HEADERS)))
        return {"status": "found", "results": [{"content": "x"}]}
    tools = cli.mcp_tools(client_token="tok123")
    nombres = {t["name"] for t in tools}
    assert "andromeda_list_conversations" not in nombres and "andromeda_read_file" not in nombres
    assert {"andromeda_search_memory", "andromeda_search_wiki"} <= nombres
    cli._EXTRA_HEADERS["X-Andromeda-Mcp-Client"] = "tok123"
    try:
        r = cli.mcp_handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": "andromeda_search_memory", "arguments": {"query": "q", "project": "alfa"}}},
                           "http://b", post=post, client_token="tok123")
    finally:
        cli._EXTRA_HEADERS.clear()
    assert r["result"]["isError"] is False
    url, data, h = vistos[0]
    assert url == "http://b/api/memory-mcp/query" and data["project"] == "alfa" and h["X-Andromeda-Mcp-Client"] == "tok123"
    assert "tok123" not in url


def test_wiki_por_mcp_con_el_ambito_del_cliente(c, tmp_path):
    from app.memory import wiki as wk
    dd = tmp_path / "datos"
    wk._save_pages(dd, [{"id": "wk_a", "kind": "topic", "title": "Despliegue Alfa", "scope": "project:alfa",
                         "body": "- El despliegue de Alfa es los martes [1]", "sources": [], "status": "published", "fp": ""}])
    a = _nuevo(c, projects=["alfa"])
    b = _nuevo(c, name="otro", projects=["beta"])
    h = lambda t: {"X-Andromeda-Mcp-Client": t["token"]}      # noqa: E731
    r = c.post("/api/memory-mcp/wiki", json={"query": "despliegue", "project": "alfa"}, headers=h(a)).json()
    assert r["status"] == "found" and r["results"][0]["title"] == "Despliegue Alfa"
    assert c.post("/api/memory-mcp/wiki", json={"query": "despliegue", "project": "alfa"}, headers=h(b)).status_code == 403
    assert c.post("/api/memory-mcp/wiki", json={"query": "despliegue", "project": "beta"}, headers=h(b)).json()["results"] == []
