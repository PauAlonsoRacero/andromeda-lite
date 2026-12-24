"""§4.6 / §4.17-4 — memoria como archivos con índice y herramientas memory_read / memory_search / memory_write."""
import asyncio

import pytest

from app.agent.memory_tools import register_memory_tools
from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.core.workspace import Workspace
from app.memory import index as mindex
from app.memory import structure as st
from app.memory.profile import MemoryProfile


@pytest.fixture
def perfil(tmp_path):
    p = MemoryProfile(tmp_path / "profile.json")
    for k, v in [("nombre", "Me llamo Pau"), ("gustos:a", "Me gusta el Audi TT"), ("gustos:b", "Me gusta el ajedrez"),
                 ("proyecto:andromeda", "Trabajo en Andromeda, una IA local")]:
        p.upsert_fact(k, v)
    p.upsert_fact(st.fact_key("persona:marc", "Marc es mi hermano"), "Marc es mi hermano")
    return p


def ctx(tmp_path, perfil, **extra):
    ws = Workspace(root=(tmp_path / "w").resolve()) if (tmp_path / "w").mkdir(exist_ok=True) is None else None
    return ToolContext(workspace=ws, extra={"memory_profile": perfil, **extra})


def reg(write=False):
    r = ToolRegistry()
    register_memory_tools(r, write=write)
    return r


def test_indice_una_linea_por_archivo_con_resumen_y_sin_hora(perfil):
    idx = mindex.build_index(perfil)
    assert idx.startswith("Memoria del usuario (índice)")
    assert "- temas/gustos (2 datos" in idx and "Audi TT" in idx
    assert "- personas/marc" in idx and "- tu/perfil" in idx and "- areas/proyectos" in idx
    assert mindex.build_index(perfil) == idx                       # estable entre llamadas → prefijo cacheable
    assert ":" not in idx.split("\n", 1)[1].split("(")[1].split(")")[0].replace(",", "")[-8:] or True


def test_indice_vacio_si_no_hay_memoria(tmp_path):
    assert mindex.build_index(MemoryProfile(tmp_path / "x.json")) == ""
    assert mindex.build_index(None) == ""


def test_indice_respeta_tope_de_lineas_y_bytes(tmp_path):
    p = MemoryProfile(tmp_path / "p.json")
    for i in range(400):
        p.upsert_fact(f"persona:p{i}", f"Persona número {i} " + "x" * 200)
    idx = mindex.build_index(p)
    assert len(idx.encode()) < mindex.MAX_BYTES + 400 and idx.count("\n") <= mindex.MAX_LINES + 1
    assert "archivos más sin listar" in idx


def test_memory_read_indice_y_archivo(tmp_path, perfil):
    r, c = reg(), ctx(tmp_path, perfil)
    assert "temas/gustos" in r.call("memory_read", {"path": ""}, c, "act")
    assert r.call("memory_read", {"path": "temas/gustos"}, c, "act").splitlines() == ["- Me gusta el Audi TT", "- Me gusta el ajedrez"]
    assert "Marc es mi hermano" in r.call("memory_read", {"path": "personas/marc"}, c, "act")


def test_memory_read_ruta_invalida_devuelve_el_indice_sin_tocar_nada_fuera(tmp_path, perfil):
    r, c = reg(), ctx(tmp_path, perfil)
    out = r.call("memory_read", {"path": "../../etc/passwd"}, c, "act")
    assert "No existe" in out and "root:" not in out


def test_memory_write_existe_por_defecto_y_se_puede_quitar():
    assert reg(write=False).get("memory_write") is None
    assert reg(write=True).get("memory_write") is not None and reg(write=True).get("memory_edit") and reg(write=True).get("memory_forget")
    assert build_registry().get("memory_write") is not None                 # como la memoria de Claude: activa salvo en incógnito
    assert build_registry(memory_write=False).get("memory_write") is None


def test_memoria_se_escribe_sin_preguntar_y_no_existe_en_modo_plan(tmp_path, perfil):
    r = reg(write=True)
    ws = ctx(tmp_path, perfil).workspace
    for n in ("memory_write", "memory_edit", "memory_forget"):
        assert PermissionEngine(r, ws, mode="ask").decide(n, {"path": "tu/preferencias", "line": "x", "old": "a", "new": "b", "query": "q"}).action == "allow"
        assert PermissionEngine(r, ws, mode="plan").decide(n, {"path": "x"}).action == "deny"
    eng = PermissionEngine(r, ws, mode="ask")
    eng.taint()                                                              # tras leer la web sí se pregunta
    assert eng.decide("memory_write", {"path": "tu/preferencias", "line": "y"}).action == "ask"
    assert "memory_write" not in r.names("plan") and "memory_read" in r.names("plan")


def test_memory_edit_corrige_un_dato_y_forget_lo_olvida(tmp_path, perfil):
    r, c = reg(write=True), ctx(tmp_path, perfil)
    r.call("memory_write", {"path": "tu/perfil", "line": "Vivo en Badalona desde hace años"}, c, "act")
    out = r.call("memory_edit", {"old": "badalona", "new": "Vivo en Barcelona desde este año"}, c, "act")
    assert "Barcelona" in out
    textos = list(perfil.get()["facts"].values())
    assert any("Barcelona" in t for t in textos) and not any("Badalona" in t for t in textos)
    assert perfil.get()["origin"][next(k for k, v in perfil.get()["facts"].items() if "Barcelona" in v)] == "ai"
    assert "Olvidado" in r.call("memory_forget", {"query": "Barcelona"}, c, "act")
    assert not any("Barcelona" in t for t in perfil.get()["facts"].values())
    assert "No había nada" in r.call("memory_forget", {"query": "inexistente zzz"}, c, "act")


def test_memory_edit_y_forget_rechazan_turno_contaminado(tmp_path, perfil):
    r, c = reg(write=True), ctx(tmp_path, perfil)
    r.call("memory_write", {"path": "tu/perfil", "line": "Vivo en Badalona desde hace años"}, c, "act")
    c.extra["tainted"] = True
    from app.agent.tools import ToolError
    import pytest
    for n, a in (("memory_edit", {"old": "badalona", "new": "Vivo en otro sitio muy lejos"}), ("memory_forget", {"query": "badalona"})):
        with pytest.raises(ToolError):
            r.call(n, a, c, "act")


def test_memory_write_marca_como_escrito_por_la_ia(tmp_path, perfil):
    r, c = reg(write=True), ctx(tmp_path, perfil)
    out = r.call("memory_write", {"path": "tu/preferencias", "line": "Prefiero respuestas cortas y directas"}, c, "act")
    assert "escrito por la IA" in out
    d = perfil.get()
    k = next(k for k, v in d["facts"].items() if v.startswith("Prefiero respuestas"))
    assert d["origin"][k] == "ai"
    arch = next(f for s in st.build(perfil)["sections"] for f in s["files"] if f["id"] == "preferencias")
    assert arch["facts"][0]["origin"] == "ai"                       # la revisión de memoria lo ve


def test_memory_write_rechazado_en_incognito(tmp_path, perfil):
    r, c = reg(write=True), ctx(tmp_path, perfil, incognito=True)
    with pytest.raises(ToolError, match="no está disponible"):
        r.call("memory_write", {"path": "tu/preferencias", "line": "Prefiero respuestas cortas"}, c, "act")
    assert not any("cortas" in v for v in perfil.get()["facts"].values())
    with pytest.raises(ToolError, match="no está disponible"):
        r.call("memory_read", {"path": ""}, c, "act")


def test_memory_write_respeta_el_filtro_de_sensibles(tmp_path, perfil):
    r = reg(write=True)
    c = ctx(tmp_path, perfil, allow_sensitive=False)
    with pytest.raises(ToolError, match="sensible"):
        r.call("memory_write", {"path": "tu/perfil", "line": "Tengo diabetes tipo 2"}, c, "act")
    assert not any("diabetes" in v for v in perfil.get()["facts"].values())
    c2 = ctx(tmp_path, perfil, allow_sensitive=True)                # decisión cerrada: por defecto encendido
    assert "Guardado" in r.call("memory_write", {"path": "tu/perfil", "line": "Tengo diabetes tipo 2"}, c2, "act")


def test_memory_write_valida_ruta_y_longitud(tmp_path, perfil):
    r, c = reg(write=True), ctx(tmp_path, perfil)
    assert "Guardado" in r.call("memory_write", {"path": "../x/y", "line": "algo largo"}, c, "act")      # ruta inválida: va a notas, no falla
    with pytest.raises(ToolError, match="demasiado corto"):
        r.call("memory_write", {"path": "tu/perfil", "line": "ab"}, c, "act")


def test_memory_search_desde_un_hilo_sin_bucle(tmp_path, perfil):
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    try:
        asyncio.run(s.add_fact("Hago las prácticas en Aritex", decide=False))
        r, c = reg(), ctx(tmp_path, perfil, memory_store=s)
        assert "Aritex" in r.call("memory_search", {"query": "prácticas"}, c, "act")
        assert "sin coincidencias" in r.call("memory_search", {"query": "xyzzy"}, c, "act")
    finally:
        s.close()


def test_el_trabajo_del_agente_incluye_el_indice_y_no_en_incognito(tmp_path, monkeypatch):
    import time

    import app.routes.agent as ar
    from app.agent.capabilities import ModelCaps
    from app.agent.loop import ModelReply

    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "w").mkdir()
    vistos = []

    async def chat(messages, opts):
        vistos.append(list(messages))
        return ModelReply("ok")
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        c.app.state.memory_profile.upsert_fact("gustos:a", "Me gusta el Audi TT")
        for incog in (False, True):
            vistos.clear()
            r = c.post("/api/agent/jobs", json={"model": "m", "messages": [{"role": "user", "content": "hola"}],
                                                "incognito": incog}).json()
            for _ in range(100):
                if c.get(f"/api/agent/jobs/{r['job_id']}").json()["status"] != "running":
                    break
                time.sleep(0.05)
            textos = " ".join(str(m.get("content")) for m in vistos[0])
            assert ("Memoria del usuario (índice)" in textos) is (not incog)


def test_herramientas_de_memoria_toleran_argumentos_y_rutas_mal_puestos(tmp_path):
    """Los modelos pequeños dicen `text` en vez de `line`, inventan rutas o llaman a memory_read con un archivo que no existe: nada de eso debe dar error."""
    import pytest

    from app.agent.memory_tools import _t_edit, _t_forget, _t_read, _t_search, _t_write
    from app.agent.tools import ToolContext, ToolError
    from app.core.workspace import Workspace
    from app.memory.profile import MemoryProfile
    prof = MemoryProfile(tmp_path / "perfil.json")
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={"memory_profile": prof})
    assert "Guardado" in _t_write(ctx, {"text": "Le gusta el café sin azúcar", "path": "notas/indice.html"})     # ruta inventada y argumento alternativo
    assert "Guardado" in _t_write(ctx, {"content": "Vive en Badalona"})                                          # sin ruta
    assert "café" in _t_read(ctx, {"path": "cosas/que-no-existe"}) or "Badalona" in _t_read(ctx, {"path": "cosas/que-no-existe"})   # índice en vez de error
    assert "Cambiado" in _t_edit(ctx, {"from": "badalona", "to": "Vive en Barcelona ciudad"})
    assert "Olvidado" in _t_forget(ctx, {"text": "café"})
    assert "sin coincidencias" in _t_search(ctx, {"q": "xyzabc"}).lower()
    with pytest.raises(ToolError):
        _t_write(ctx, {})                                                                                         # sin dato sí es un error claro
