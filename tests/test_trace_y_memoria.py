"""Consola total (middleware, httpx, memoria normalizada)."""
import asyncio

from app.memory.normalize import clean_fact, es_preferencia_de_idioma
from app.observability import diagnostics as diag


def test_clean_fact_normaliza():
    assert clean_fact("ME GUSTA EL INGLÉS") == "Me gusta el inglés"
    assert clean_fact("ME GUSTA EL INGLÉS", capitalize=False) == "Me gusta el inglés"   # los gritos se corrigen y se capitaliza
    assert clean_fact("  el   usuario​ vive  en  Badalona 😀 ") == "El usuario vive en Badalona"
    assert clean_fact("Precio 20 € y 5%") == "Precio 20 € y 5%"
    assert clean_fact("") == "" and clean_fact("😀😀") == ""
    assert len(clean_fact("a" * 1000)) <= 601


def test_idioma():
    assert es_preferencia_de_idioma("I prefer to talk in english")
    assert es_preferencia_de_idioma("Prefiero hablar en español")
    assert not es_preferencia_de_idioma("Me gusta el alemán")


def test_perfil_guarda_limpio_y_el_idioma_sustituye(tmp_path):
    from app.memory import index as mindex
    from app.memory.profile import MemoryProfile
    p = MemoryProfile(tmp_path / "p.json")
    mindex.write_line(p, "temas/gustos", "ME GUSTA EL CAFÉ MUCHO")
    mindex.write_line(p, "notas/notas", "I prefer to talk in english")
    mindex.write_line(p, "notas/notas", "Prefiero hablar en español")
    facts = p.get()["facts"]
    assert "Me gusta el café mucho" in facts.values()
    assert [v for k, v in facts.items() if k == "idioma"] == ["Prefiere que le hablen en español"]


def test_middleware_registra_peticiones():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.observability.tracing import RequestTrace
    app = FastAPI()

    @app.post("/api/x")
    async def x(b: dict):
        return {"ok": 1}

    @app.get("/api/boom")
    async def boom():
        raise RuntimeError("fallo")
    app.add_middleware(RequestTrace)
    diag.set_enabled(True)
    diag.clear()
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/x", json={"a": 1, "token": "secreto"}).status_code == 200
    assert c.get("/api/boom").status_code == 500
    ev = diag.get_events(category="http")
    txt = " ".join(e["event"] for e in ev)
    assert "POST /api/x → 200" in txt and "GET /api/boom" in txt
    post = next(e for e in ev if "POST /api/x" in e["event"])
    det = post["detail"]
    assert "secreto" not in det and '"a":' not in det             # A1: por defecto el cuerpo de la petición no se guarda
    assert any(e["level"] == "error" for e in ev)
    diag.set_content_logging(True)                               # con «contenido» sí, y sin secretos
    try:
        diag.clear()
        c.post("/api/x", json={"a": 1, "token": "secreto"})
        det = next(e for e in diag.get_events(category="http") if "POST /api/x" in e["event"])["detail"]
    finally:
        diag.set_content_logging(False)
    assert "secreto" not in det and '"a":' in det


def test_httpx_registra_fallos_de_conexion():
    import httpx

    from app.observability import tracing
    tracing.instrument_httpx()
    diag.set_enabled(True)
    diag.clear()

    async def go():
        async with httpx.AsyncClient() as c:
            try:
                await c.get("http://127.0.0.1:9/api/tags", timeout=1.0)
            except Exception:
                pass
    asyncio.run(go())
    ev = diag.get_events(category="red")
    assert ev and "FALLÓ" in ev[-1]["event"] and ev[-1]["level"] == "error"


def test_agente_no_deja_pensar_a_qwen3_por_defecto(monkeypatch):
    from app.inference.backend import OllamaBackend
    monkeypatch.delenv("ANDROMEDA_AGENT_THINK_LEVEL", raising=False)
    assert OllamaBackend("http://x", "qwen3:8b").build_chat_body([], {}).get("think") is False
    assert "think" not in OllamaBackend("http://x", "llama3.1:8b").build_chat_body([], {})
    monkeypatch.setenv("ANDROMEDA_AGENT_THINK_LEVEL", "high")
    assert OllamaBackend("http://x", "qwen3:8b").build_chat_body([], {}).get("think") is True
