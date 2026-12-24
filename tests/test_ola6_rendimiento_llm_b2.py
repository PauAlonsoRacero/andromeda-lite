"""Ola 6 (ronda 2-B, restos): R3 mapa del proyecto en caché por huella y fuera del bucle, R6 plugins/skills/sondeo de Ollama fuera
del camino crítico del arranque, R10 tareas programadas e informe diario como generaciones de FONDO."""
import asyncio
import inspect
import time
from pathlib import Path
from types import SimpleNamespace

from app.code import project_map as pm


# ── R3 resto ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r3_mapa_en_cache_no_se_regenera_si_no_cambia_y_si_cambia_si(tmp_path, monkeypatch):
    pm._CACHE.clear()
    (tmp_path / "a.py").write_text("x")
    (tmp_path / "README.md").write_text("# Hola\n")
    llamadas = []
    orig = pm.system_layer
    monkeypatch.setattr(pm, "system_layer", lambda r: (llamadas.append(1), orig(r))[1])
    t1 = pm.system_layer_cached(tmp_path)
    t2 = pm.system_layer_cached(tmp_path)
    t3 = pm.system_layer_cached(tmp_path)
    assert t1 == t2 == t3 and len(llamadas) == 1                  # editar el contenido de a.py no cambia el mapa (sin tamaños)
    (tmp_path / "a.py").write_text("y" * 999)
    assert pm.system_layer_cached(tmp_path) == t1 and len(llamadas) == 1
    (tmp_path / "nuevo.py").write_text("z")                       # crear un archivo cambia el mtime de la carpeta → se regenera
    time.sleep(0.01)
    t4 = pm.system_layer_cached(tmp_path)
    assert "nuevo.py" in t4 and len(llamadas) == 2
    (tmp_path / "sub").mkdir()
    assert "sub/" in pm.system_layer_cached(tmp_path)


def test_r3_agent_usa_la_version_en_cache_en_un_hilo():
    from app.routes import agent
    src = inspect.getsource(agent.start_job_body)
    assert "system_layer_cached" in src and "asyncio.to_thread(_mapa" in src


# ── R6 resto ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r6_registro_diferido_nace_vacio_y_se_rellena_con_set_extra_dirs(tmp_path):
    from app.skills.loader import SkillRegistry
    sk = tmp_path / "f" / "demo"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: demo\ndescription: hace cosas de demo\n---\ncuerpo\n", encoding="utf-8")
    reg = SkillRegistry(tmp_path / "f", tmp_path / "u", defer=True)
    assert reg.skills == {} and reg.match("demo") == []           # «cargando»: vacío pero usable, sin excepciones
    assert reg.set_extra_dirs([]) >= 1 and "demo" in reg.skills
    assert len(SkillRegistry(tmp_path / "f", tmp_path / "u").skills) == len(reg.skills)   # el modo normal no cambia


def test_r6_lifespan_carga_skills_en_segundo_plano_y_los_endpoints_informan(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SKILLS_BG", "1")
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        assert hasattr(c.app.state, "skills_loading")
        fin = time.time() + 30
        while c.app.state.skills_loading and time.time() < fin:
            time.sleep(0.05)
        r = c.get("/api/skills")
        assert r.status_code == 200 and r.json()["loading"] is False and len(r.json()["skills"]) > 0
        assert c.app.state.skills_task is not None
        # recarga manual repetida: segura (idempotente)
        assert c.app.state.skill_registry.set_extra_dirs([]) == len(c.app.state.skill_registry.skills)


def test_r6_sondeo_de_ollama_ya_no_bloquea_el_lifespan():
    from app import lifespan
    src = inspect.getsource(lifespan)
    assert "async def _sondear_ollama" in src and 'name="sondeo-ollama"' in src
    # el `await resolve_ollama_url` solo ocurre dentro del sondeo, nunca en el cuerpo directo del lifespan
    antes, dentro = src.split("async def _sondear_ollama", 1)
    assert "await resolve_ollama_url" not in antes and "enabled_skill_dirs" not in antes.split("def _cargar_skills_y_plugins")[0]
    # y el calentamiento se lanza con la URL ya resuelta, dentro del sondeo
    from app.core import ollama_boot                                # el cuerpo del sondeo vive en core/ollama_boot.py (presupuesto de tamaño)
    assert "warmup_models(" in inspect.getsource(ollama_boot) and "sondear_ollama(" in dentro.split("async def _sondear_ollama_seguro")[0]


# ── R10 resto ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r10_tarea_programada_corre_como_fondo(monkeypatch):
    from app.inference import single_model as sm
    from app.routes import schedules
    vistos = []

    async def agente(task):
        vistos.append(sm._BG.get())
        return "ok"
    monkeypatch.setattr("app.core.schedule_agent.make_agent_runner", lambda app: agente)
    runner = schedules.build_runner(SimpleNamespace(state=SimpleNamespace()))
    assert asyncio.run(runner({"tools": "read", "prompt": "x"})) == "ok"
    assert vistos == [True] and sm._BG.get() is False             # dentro es fondo; fuera, el contexto se restaura


def test_r10_tarea_sin_herramientas_pide_el_turno_de_generacion_como_fondo(monkeypatch):
    from app.inference import single_model as sm
    from app.routes import schedules
    visto = {}

    class Slot:
        async def __aenter__(self):
            visto["bg"] = sm._BG.get()

        async def __aexit__(self, *a):
            return False

    class R:
        def raise_for_status(self): pass
        def json(self): return {"message": {"content": "hecho"}}

    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return R()

    async def ens(*a, **k): return []
    monkeypatch.setattr(sm, "generation_slot", lambda base, model=None: Slot())
    monkeypatch.setattr(sm, "ensure_logged", ens)
    monkeypatch.setattr("app.providers.ollama_http.session", C)
    reg = SimpleNamespace(available_models=["m"], orchestrator_model="m")
    app = SimpleNamespace(state=SimpleNamespace(registry=reg, settings=SimpleNamespace(ollama_base_url="http://x:1")))
    assert asyncio.run(schedules.build_runner(app)({"prompt": "hola"})) == "hecho" and visto == {"bg": True}


def test_r10_informe_diario_resume_como_fondo(monkeypatch):
    import httpx
    from app.core import daily_report as dr
    from app.inference import single_model as sm
    visto = {}

    class Slot:
        async def __aenter__(self):
            visto["bg"] = sm._BG.get()

        async def __aexit__(self, *a):
            return False

    class R:
        def raise_for_status(self): pass
        def json(self): return {"message": {"content": "- punto"}}

    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return R()

    async def ens(*a, **k): return []
    monkeypatch.setattr(sm, "generation_slot", lambda base, model=None: Slot())
    monkeypatch.setattr(sm, "ensure_logged", ens)
    monkeypatch.setattr(httpx, "AsyncClient", C)
    reg = SimpleNamespace(available_models=["m"], orchestrator_model="m")
    app = SimpleNamespace(state=SimpleNamespace(registry=reg, settings=SimpleNamespace(ollama_base_url="http://x:1")))
    assert asyncio.run(dr.make_summarizer(app)("texto", 100)) == "- punto" and visto == {"bg": True}
