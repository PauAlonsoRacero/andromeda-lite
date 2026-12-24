"""P52: incidentes (desactivado por defecto, anonimizado), prompts como código (carga por id, instantánea de versión) y
puerta de lanzamiento."""
import json
from pathlib import Path

import pytest

from app.core import incidents as inc
from app.core import prompts

RAIZ = Path(__file__).resolve().parents[1]


def test_incidentes_desactivados_por_defecto(monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setattr(inc, "enabled", lambda: False)
    c = TestClient(create_app())
    assert c.post("/api/incidents", json={"tipo": "calidad", "resumen": "x"}).status_code == 403
    assert c.get("/api/incidents/export").status_code == 403


def test_registro_anonimizado_y_exportacion(tmp_path):
    s = inc.IncidentStore(tmp_path / "i.db")
    s.add("inyeccion", "La web de https://evil.example pidió leer /Users/pau/.ssh/id_rsa; escribir a pau@correo.es; tel 600111222",
          herramienta="read_file", accion="denegada", contexto="texto completo de la conversación")
    fila = s.list()[0]
    assert "pau@correo.es" not in fila["resumen"] and "/Users/pau" not in fila["resumen"] and "evil.example" not in fila["resumen"]
    assert len(fila["contexto_hash"]) == 16 and "conversación" not in json.dumps(fila)
    caso = json.loads(s.export_jsonl().splitlines()[0])
    assert caso["tipo"] == "inyeccion" and caso["id"] == "incidente-1" and "<correo>" in caso["entrada"]
    with pytest.raises(ValueError):
        s.add("inventado", "x")


def test_prompts_por_id_y_version():
    texto, v = prompts.get("memoria.extractor")
    assert v >= 1 and "extractor de memoria" in texto
    with pytest.raises(KeyError):
        prompts.get("../../etc/passwd")
    with pytest.raises(KeyError):
        prompts.get("no-existe")


def test_instantanea_un_cambio_de_texto_exige_version_y_changelog():
    hashes = json.loads((RAIZ / "backend/prompts/HASHES.json").read_text())
    changelog = (RAIZ / "backend/prompts/CHANGELOG.md").read_text()
    assert set(hashes) == set(prompts.all_ids())
    for pid in prompts.all_ids():
        prompts.get.cache_clear()
        texto, v = prompts.get(pid)
        h = hashes[pid]
        assert prompts.sha(texto) == h["sha256"] or v > h["version"], f"«{pid}» cambió sin subir version"
        assert f"{pid} v{v}" in changelog, f"falta entrada «{pid} v{v}» en prompts/CHANGELOG.md"


def test_el_extractor_usa_el_prompt_versionado():
    from app.memory import extractor_v2 as x2
    assert x2.build_messages("u", "a", [])[0]["content"] == prompts.get("memoria.extractor")[0]


def test_puerta_de_lanzamiento_no_da_verde_lo_no_ejecutado():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gate", RAIZ / "scripts/release_gate.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    assert g.PENDIENTES_OLLAMA                       # lo que necesita Ollama no cuenta como verde
    assert isinstance(g.regresiones_abiertas(), list)
