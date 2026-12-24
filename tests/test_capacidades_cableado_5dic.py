"""Cableado del enrutador de capacidades al bucle del agente (5-dic). Sin Ollama ni modelos: BM25 + embebedor falso."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.capabilities import agent_hook as ah
from app.capabilities import registry as R
from app.capabilities.embedder import ClientEmbedder, HashEmbedder
from app.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:1"          # inalcanzable: fuerza BM25


@pytest.fixture(scope="module")
def sk_reg():
    return SkillRegistry(ROOT / "config" / "skills")


@pytest.fixture()
def hub(tmp_path, sk_reg):
    h = ah.CapabilityHub(tmp_path)
    h.sync_registry(skills=list(sk_reg.skills.values()))
    return h


def _req(hub=None):
    st = SimpleNamespace(mcp_manager=None)
    if hub is not None:
        st.capability_hub = hub
    return SimpleNamespace(app=SimpleNamespace(state=st))


def _msgs(t):
    return [{"role": "user", "content": t}]


def _plan(tmp_path, sk_reg, texto, **body):
    return asyncio.run(ah.plan_turn(_req(), BASE, _msgs(texto), body, tmp_path, sk_reg=sk_reg))


def test_ruta_skill_real_y_ninguna(tmp_path, sk_reg):
    d = _plan(tmp_path, sk_reg, "revisa este pull request y dime si hay bugs o problemas de seguridad")
    assert d.outcome == "ROUTE" and d.capability_id == "skill:code-review"
    assert _plan(tmp_path, sk_reg, "cuéntame un chiste sobre gatos").outcome == "NINGUNA"


def test_skills_pendientes_de_gate_no_se_activan_solas(hub):
    assert hub.registry.get("skill:pipeline-ci").enabled is False
    assert hub.registry.get("skill:code-review").enabled is True


def test_barra_y_texto_vacio_no_enrutan(tmp_path, sk_reg):
    assert _plan(tmp_path, sk_reg, "/code-review esto") is None
    assert _plan(tmp_path, sk_reg, "   ") is None


def test_apagado_por_variable(tmp_path, sk_reg, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_CAPABILITY_ROUTER", "0")
    assert _plan(tmp_path, sk_reg, "revisa este pull request") is None


def test_sin_registro_de_skills_no_falla(tmp_path):
    assert asyncio.run(ah.plan_turn(_req(), BASE, _msgs("hola"), {}, tmp_path, sk_reg=None)) is None


def test_incognito_no_escribe_nada(tmp_path, sk_reg):
    _plan(tmp_path, sk_reg, "revisa este pull request y dime si hay bugs", incognito=True)
    assert not (tmp_path / "capabilities" / "decisions.jsonl").exists()


def test_registro_solo_metadatos_sin_texto_del_usuario(tmp_path, sk_reg):
    secreto = "contraseña-zorro-9931 revisa este pull request y dime si hay bugs"
    _plan(tmp_path, sk_reg, secreto)
    f = tmp_path / "capabilities" / "decisions.jsonl"
    assert f.exists()
    txt = f.read_text(encoding="utf-8")
    assert "zorro" not in txt and "9931" not in txt
    assert {"outcome", "cap", "k"} <= set(json.loads(txt.splitlines()[0]))


def test_merge_no_duplica_si_el_router_de_skills_ya_la_eligio(sk_reg):
    from app.skills.router import Selection
    cap = SimpleNamespace(outcome="ROUTE", capability_id="skill:code-review", k=1, delivery_mode="auto", reason="x", missing_inputs=[])
    sd = SimpleNamespace(selected=[Selection("code-review", "code-review", "x", 0, [], 10, "", False)], budget={})
    hint, res = ah.merge_into_skill_decision(sd, cap, sk_reg)
    assert hint == "" and res["capability"] == "skill:code-review" and len(sd.selected) == 1


def test_merge_activa_si_hay_hueco_y_sugiere_si_no(sk_reg):
    cap = SimpleNamespace(outcome="ROUTE", capability_id="skill:code-review", k=1, delivery_mode="auto", reason="x", missing_inputs=[])
    sd = SimpleNamespace(selected=[], budget={"max_tokens": 5000})
    hint, _ = ah.merge_into_skill_decision(sd, cap, sk_reg, max_skills=1)
    assert hint == "" and [s.id for s in sd.selected] == ["code-review"]
    sd2 = SimpleNamespace(selected=[], budget={"max_tokens": 5000})
    cap.delivery_mode = "on_demand"
    hint2, _ = ah.merge_into_skill_decision(sd2, cap, sk_reg)
    assert "use_skill" in hint2 and sd2.selected == []


def test_merge_clarify_pide_datos(sk_reg):
    cap = SimpleNamespace(outcome="CLARIFY", capability_id="skill:code-review", k=1, delivery_mode="auto", reason="x", missing_inputs=["archivo"])
    hint, res = ah.merge_into_skill_decision(None, cap, sk_reg)
    assert "archivo" in hint and res["outcome"] == "CLARIFY"


def test_merge_ninguna_o_none_no_hace_nada(sk_reg):
    assert ah.merge_into_skill_decision(None, None, sk_reg) == ("", None)
    assert ah.merge_into_skill_decision(None, SimpleNamespace(outcome="NINGUNA"), sk_reg) == ("", None)


def test_embebedor_cliente_puente_sincrono():
    class Cli:
        model = "nomic-embed-text"

        def digest_of(self):
            return "abc123"

        async def embed_batch(self, ts, kind="document"):
            return [[1.0, 0.0, 0.5, 0.0] for _ in ts]

        async def embed_one(self, t, kind="query"):
            return [1.0, 0.0, 0.5, 0.0]

    async def go():
        e = ClientEmbedder(Cli(), asyncio.get_running_loop(), dim=4)
        return e, await asyncio.to_thread(e.embed_query, "hola"), await asyncio.to_thread(e.embed_docs, ["a", "b"])

    e, v, docs = asyncio.run(go())
    assert len(v) == 4 and len(docs) == 2 and "nomic-embed-text" in e.key


def test_hub_con_embebedor_falso_sincroniza_indice_y_enruta(tmp_path, sk_reg):
    h = ah.CapabilityHub(tmp_path)
    h.sync_registry(skills=list(sk_reg.skills.values()))

    async def fake(base):
        return HashEmbedder()
    h.embedder = fake
    d = asyncio.run(h.decide(BASE, "genera un archivo Word con un informe de tres secciones"))
    assert d.outcome in ("ROUTE", "CLARIFY") and d.k >= 1       # HashEmbedder es léxico: no se exige la skill exacta
    assert (tmp_path / "capabilities" / "index.json").exists()


def test_hub_degrada_a_bm25_si_fallan_los_embeddings(tmp_path, sk_reg):
    class Roto(HashEmbedder):
        def embed_docs(self, t):
            raise RuntimeError("ollama caído")
    h = ah.CapabilityHub(tmp_path)
    h.sync_registry(skills=list(sk_reg.skills.values()))

    async def fake(base):
        return Roto()
    h.embedder = fake
    d = asyncio.run(h.decide(BASE, "hazme una presentación PowerPoint con notas del orador"))
    assert "BM25" in d.reason and d.capability_id == "skill:crear-pptx"


# ── rutas HTTP ──────────────────────────────────────────────────────────────
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    return TestClient(create_app())


def test_rutas_estado_ruta_decisiones_y_feedback(client):
    r = client.get("/api/capabilities")
    assert r.status_code == 200
    r = client.post("/api/capabilities/route", json={"query": "revisa este pull request y dime si hay bugs"})
    assert r.status_code == 200 and "outcome" in r.json()
    assert client.get("/api/capabilities/decisions").status_code == 200
    casos = [{"query": c["query"], "expected": c["expected"], "partition": "test", "risk": "low", "source": "curated", "group": c["group"]}
             for c in json.loads((ROOT / "backend" / ".." / "eval" / "andromeda_suites" / "datos" / "capacidades_casos.json").read_text(encoding="utf-8"))["casos"][:12]]
    r = client.post("/api/capabilities/bench", json={"cases": casos, "partition": None, "base": BASE})
    assert r.status_code == 200 and r.json()["n"] >= 1
    r = client.post("/api/capabilities/feedback", json={"id": "skill:code-review", "verdict": "useful"})
    assert r.status_code == 200, r.text
    assert client.post("/api/capabilities/feedback", json={"id": "", "verdict": "useful"}).status_code == 400


def test_evento_capability_route_en_agent():
    src = (ROOT / "backend" / "app" / "routes" / "agent.py").read_text(encoding="utf-8")
    assert '"type": "capability_route"' in src and "_caph.plan_turn" in src and "merge_into_skill_decision" in src
