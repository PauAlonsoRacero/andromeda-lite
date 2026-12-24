"""NEW-49 — perfil de huella mínima: apaga lo pesado (precarga, descargas y trabajos de fondo, vigilantes, esquemas completos, modelos
grandes), enseña qué se pierde ANTES de activarlo, no cambia permisos, vuelve a `full` con un cambio y solo compara mediciones REALES.
Lo que no se ejecuta aquí: medir en hardware limitado de verdad (el test comprueba el mecanismo de medición, no un ahorro concreto)."""
import inspect
from pathlib import Path

import pytest

from app.core import footprint as fp

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _sin_env(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_FOOTPRINT", raising=False)


def test_por_defecto_completo_y_volver_es_un_cambio(tmp_path):
    assert fp.active(tmp_path) == "full" and all(fp.allows(s, tmp_path) for s in fp.STEPS)
    fp.set_profile("minimal", tmp_path)
    assert fp.active(tmp_path) == "minimal" and not any(fp.allows(s, tmp_path) for s in fp.STEPS)
    fp.set_profile("full", tmp_path)
    assert fp.active(tmp_path) == "full"
    with pytest.raises(ValueError):
        fp.set_profile("ultra", tmp_path)


def test_muestra_lo_que_se_pierde_antes_de_activarlo(tmp_path):
    st = fp.status(tmp_path)
    assert st["profile"] == "full" and st["restart_required"]
    assert {x["id"] for x in st["loses"]} == set(fp.STEPS)
    assert "permisos y aprobaciones" in st["security_untouched"]


def test_los_permisos_no_cambian(tmp_path, monkeypatch):
    from app.agent.permission_matrix import calcular
    antes = calcular()
    fp.set_profile("minimal", tmp_path)
    monkeypatch.setenv("ANDROMEDA_FOOTPRINT", "minimal")
    assert calcular() == antes
    for paso in fp.STEPS:                                               # ningún paso del perfil es de seguridad
        assert not any(p in paso for p in ("permission", "policy", "sandbox", "offline", "egress", "scan", "security"))
    assert "footprint" not in inspect.getsource(__import__("app.agent.permissions", fromlist=["x"]))


def test_medicion_honesta_solo_compara_lo_medido(tmp_path):
    assert fp.comparison(tmp_path)["startup_ms"]["source"] == "unknown"
    fp.record_startup(2000, 400_000_000, tmp_path)                    # arranque con perfil completo
    c = fp.comparison(tmp_path)
    assert c["startup_ms"] == {"full": 2000.0, "minimal": None, "saved": None, "source": "unknown"}   # falta el otro: desconocido
    fp.set_profile("minimal", tmp_path)
    fp.record_startup(1200, 250_000_000, tmp_path)
    c = fp.comparison(tmp_path)
    assert c["startup_ms"] == {"full": 2000.0, "minimal": 1200.0, "saved": 800.0, "source": "measured"}
    assert c["rss_mb"]["saved"] == 150.0 and c["rss_mb"]["source"] == "measured"
    fp.record_startup(1100, None, tmp_path)                             # memoria no medible → desconocida, nunca inventada
    assert fp.comparison(tmp_path)["rss_mb"]["source"] == "unknown"


def test_rss_se_mide_de_verdad():
    v = fp.rss_bytes()
    assert v is None or v > 1_000_000


def test_modelos_pequenos_y_esquemas_compactos(tmp_path, monkeypatch):
    from app.core.model_recommend import recommend
    grande = recommend(64)
    assert grande["footprint"] == "full"
    monkeypatch.setenv("ANDROMEDA_FOOTPRINT", "minimal")
    chico = recommend(64)
    assert chico["footprint"] == "minimal"
    for lista in chico["categories"].values():
        assert all(m["size_gb"] <= fp.SMALL_MODEL_GB for m in lista)
    assert fp.model_ok(3.0) and not fp.model_ok(9.0) and not fp.model_ok(None)


def test_el_bucle_usa_esquemas_compactos_en_minimo(tmp_path, monkeypatch):
    import asyncio

    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    vistos = []

    async def chat(messages, opts):
        vistos.append(opts.get("tools"))
        return ModelReply("hola", [])

    reg = default_registry()
    llamadas = []
    orig = reg.schemas
    reg.schemas = lambda *a, **k: (llamadas.append(k.get("compact", False)), orig(*a, **k))[1]
    monkeypatch.setenv("ANDROMEDA_FOOTPRINT", "minimal")
    asyncio.run(AgentLoop(reg, chat, ToolContext(Workspace(root=root.resolve())), tool_mode="native", mode="act").run(
        [{"role": "user", "content": "x"}]))
    assert llamadas and all(llamadas)


def test_el_arranque_consulta_el_perfil():
    src = (ROOT / "backend" / "app" / "__init__.py").read_text(encoding="utf-8") + (ROOT / "backend" / "app" / "core" / "ollama_boot.py").read_text(encoding="utf-8")   # 4-dic: el warmup vive en ollama_boot
    for paso in ("warmup", "diag_watchers", "semantic_download", "quality_snapshots", "background_jobs"):
        assert f'allows("{paso}"' in src
    assert "record_startup(" in src


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        assert c.get("/api/power/footprint").json()["profile"] == "full"
        assert c.put("/api/power/footprint", json={"profile": "minimal"}).json()["profile"] == "minimal"
        assert c.put("/api/power/footprint", json={"profile": "x"}).json()["error_key"] == "err.footprint_bad_profile"
        assert c.put("/api/power/footprint", json={"profile": "full"}).json()["profile"] == "full"
