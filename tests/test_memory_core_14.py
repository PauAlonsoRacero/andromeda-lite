"""1.4 §9.4 — memoria por capas: núcleo fijado (opt-in) + índice + lectura bajo demanda."""
import pytest

from app.memory.index import build_core, build_index
from app.memory.profile import MemoryProfile
from tests.test_agent_loop import _client


@pytest.fixture
def prof(tmp_path):
    p = MemoryProfile(tmp_path / "perfil.json")
    p.upsert_fact("ciudad", "Vive en Badalona")
    p.upsert_fact("formato", "Prefiere respuestas concisas en español")
    p.upsert_fact("salud", "Soy católico practicante")
    return p


def test_sin_fijar_no_hay_nucleo(prof):
    assert prof.get_core() == [] and build_core(prof) == ""
    assert build_core(None) == ""


def test_fijar_y_renderizar(prof):
    prof.set_core(["ciudad", "formato"])
    b = build_core(prof)
    assert "Vive en Badalona" in b and "concisas" in b and b.startswith("Núcleo de memoria")
    assert "Badalona" not in build_index(prof).split("\n")[0]       # el índice sigue siendo un índice


def test_limites_y_rechazos(prof):
    for malo in (["no-existe"], ["salud"], "ciudad", [1]):
        with pytest.raises(ValueError):
            prof.set_core(malo)
    for i in range(9):
        prof.upsert_fact(f"gusto{i}", f"dato {i}")
    with pytest.raises(ValueError, match="máximo"):
        prof.set_core([f"gusto{i}" for i in range(9)])
    prof.upsert_fact("largo", "x" * 500)
    prof.upsert_fact("largo2", "y" * 400)
    with pytest.raises(ValueError, match="caracteres"):
        prof.set_core(["largo", "largo2"])
    assert prof.get_core() == []                 # un intento fallido no deja nada a medias


def test_sin_repetidos_y_vaciar(prof):
    assert prof.set_core(["ciudad", "ciudad"]) == ["ciudad"]
    assert prof.set_core([]) == [] and prof.get_core() == []


def test_borrar_el_dato_lo_saca_del_nucleo(prof):
    prof.set_core(["ciudad", "formato"])
    prof.delete_fact("ciudad")
    assert prof.get_core() == ["formato"] and "Badalona" not in build_core(prof)
    prof.clear_facts()
    assert build_core(prof) == ""


def test_api(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        pf = c.app.state.memory_profile
        pf.upsert_fact("ciudad", "Vive en Badalona")
        assert c.get("/api/memory/core").json()["keys"] == []
        assert c.put("/api/memory/core", json={"keys": ["ciudad"]}).json() == {"keys": ["ciudad"]}
        assert c.get("/api/memory/core").json()["keys"] == ["ciudad"]
        r = c.put("/api/memory/core", json={"keys": ["nope"]})
        assert r.status_code == 400 and "nope" in r.json()["error"]


def test_el_agente_recibe_el_nucleo_antes_del_indice(tmp_path, monkeypatch):
    import app.routes.agent as ar
    from app.agent.capabilities import ModelCaps
    from app.agent.loop import ModelReply
    vistos = []

    async def chat(messages, opts):
        vistos.append(list(messages))
        return ModelReply("ok")
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    import time
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.memory_profile.upsert_fact("ciudad", "Vive en Badalona")
        c.app.state.memory_profile.set_core(["ciudad"])
        for incog in (False, True):
            vistos.clear()
            jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "hola"}], "model": "m",
                                                  "incognito": incog}).json()["job_id"]
            for _ in range(100):
                if c.get(f"/api/agent/jobs/{jid}").json()["status"] != "running":
                    break
                time.sleep(0.05)
            sistema = [m["content"] for m in vistos[0] if m["role"] == "system"]
            tiene = [i for i, t in enumerate(sistema) if t.startswith("Núcleo de memoria")]
            if incog:
                assert not tiene, "en incógnito no se lee memoria"
            else:
                unido = "\n".join(sistema)          # el bucle puede fundir los mensajes de sistema contiguos
                assert tiene and "Memoria del usuario (índice)" in unido
                assert unido.index("Núcleo de memoria") < unido.index("Memoria del usuario (índice)")
