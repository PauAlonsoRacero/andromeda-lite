"""Auditoría 6 (2-dic): orígenes de `models/pull` y extensiones ejecutables en `save-file`."""
import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.core import model_pulls
from app.routes import save_file as sf


@pytest.mark.parametrize("n", ["qwen3:8b", "qwen2.5-coder:7b", "library/qwen3", "usuario/modelo:Q4_K_M", "hf.co/bartowski/Llama-3.2-3B-Instruct-GGUF:Q4_K_M",
                               "registry.ollama.ai/library/qwen3:8b", "gemma4:12b", "qwen3-embedding:0.6b", "bge-m3"])
def test_nombres_admitidos(n):
    assert model_pulls.is_valid_pull_name(n), n


@pytest.mark.parametrize("n", ["", " ", "a; rm -rf ~", "http://evil.example/m", "https://hf.co/x/y", "evil.example.com/x/y:1", "localhost:5000/x", "10.0.0.1/x/y",
                               "hf.co.evil.com/x/y", "../x", "a/../b", "qwen3@sha256:abc", "x y", "qwen3:8b\n", "modélo", "-x", ".x", "a" * 300, None, 5, ["a"]])
def test_nombres_rechazados(n):
    assert not model_pulls.is_valid_pull_name(n), n


def test_start_rechaza_sin_crear_trabajo():
    antes = len(model_pulls._jobs)
    with pytest.raises(ValueError):
        model_pulls.start("evil.example.com/x/y:1", "http://127.0.0.1:11434")
    assert len(model_pulls._jobs) == antes


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        yield c


def test_ruta_pull_rechaza_registro_ajeno(cli):
    r = cli.post("/api/models/pull", json={"model_name": "evil.example.com/x/y:1"})
    assert r.status_code == 400 and r.json()["error_key"] == "err.model_required"


@pytest.mark.parametrize("nombre,esperado", [("a.command", "a.command.txt"), ("A.BAT", "A.BAT.txt"), ("x.ps1", "x.ps1.txt"), ("setup.exe", "setup.exe.txt"),
                                             ("i.webloc", "i.webloc.txt"), ("informe.md", "informe.md"), ("script.py", "script.py"), ("run.sh", "run.sh"),
                                             ("sin_extension", "sin_extension")])
def test_save_file_neutraliza_solo_lo_que_se_lanza_con_doble_clic(cli, tmp_path, nombre, esperado):
    r = cli.post("/api/save-file", json={"filename": nombre, "content": "echo hola"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == esperado and r.json()["neutralized"] == (esperado != nombre)
    assert (tmp_path / "Downloads" / esperado).read_text(encoding="utf-8") == "echo hola"


def test_save_file_sigue_sin_salirse_de_descargas(cli, tmp_path):
    r = cli.post("/api/save-file", json={"filename": "../../x.command", "content": "a"})
    assert r.status_code == 200 and (tmp_path / "Downloads" / "x.command.txt").exists()


# ── AUDIT-6: llamadas a diagnostics.log con argumentos que no existen (el `except` las tragaba en silencio) ─────────────
def test_ninguna_llamada_a_diagnostics_log_usa_argumentos_inexistentes():
    import ast
    import inspect
    from pathlib import Path

    from app.observability import diagnostics
    validos = set(inspect.signature(diagnostics.log).parameters)
    alias = {"diag", "_dg", "dg", "_diag", "diagnostics", "_diagnostics"}
    raiz = Path(__file__).resolve().parents[1] / "backend" / "app"
    malas = []
    for f in raiz.rglob("*.py"):
        if f.name == "diagnostics.py":
            continue
        try:
            arbol = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(arbol):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "log"
                    and isinstance(n.func.value, ast.Name) and n.func.value.id in alias):
                extra = [k.arg for k in n.keywords if k.arg and k.arg not in validos]
                if extra:
                    malas.append(f"{f.relative_to(raiz)}:{n.lineno} {extra}")
    assert not malas, malas


# ── AUDIT-6: el exportador OTLP no respetaba «Sin red» (llamaba a una instancia y tragaba el TypeError) ──────────────────
def test_otlp_respeta_sin_red_con_la_politica_real(monkeypatch):
    from app.core import netpolicy
    from app.observability import otlp
    monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "https://trazas.ejemplo.com")
    enviados = []
    netpolicy.policy.set_offline(True)
    try:
        assert otlp.export([{"name": "s"}], post=lambda url, json: enviados.append(url)) is False
        assert enviados == []                                   # nada sale a un host remoto con «Sin red»
        monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "http://127.0.0.1:4318")
        assert otlp.export([{"name": "s"}], post=lambda url, json: enviados.append(url) or type("R", (), {"status_code": 200})()) is True
        assert enviados == ["http://127.0.0.1:4318/v1/traces"]  # y el loopback sí
        netpolicy.policy.set_offline(False)
        monkeypatch.setenv("ANDROMEDA_OTLP_ENDPOINT", "https://trazas.ejemplo.com")
        assert otlp.export([{"name": "s"}], post=lambda url, json: type("R", (), {"status_code": 200})()) is True
    finally:
        netpolicy.policy.set_offline(None)


# ── AUDIT-6: errores con clave traducible (claves ya existentes, sin i18n nuevo) ─────────────────────────────────────────
def test_resumen_de_conversacion_errores_con_error_key(cli):
    r = cli.put("/api/agent/summary/c1", json={"summary": "  "})
    assert r.status_code == 400 and r.json()["error_key"] == "err.value_empty"
    r = cli.put("/api/agent/summary/c1", json={"summary": "x" * 4001})
    assert r.status_code == 413 and r.json()["error_key"] == "err.too_large"
    r = cli.put("/api/agent/summary/c1", json={"summary": "algo"})
    assert r.status_code == 404 and r.json()["error_key"] == "err.not_found"


def test_las_claves_usadas_existen_en_los_seis_idiomas():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1] / "frontend" / "src" / "i18n"
    for idioma in ("es", "en", "de", "zh", "fr", "ca"):
        txt = (raiz / f"{idioma}.js").read_text(encoding="utf-8")
        for k in ("err.value_empty", "err.too_large", "err.not_found"):
            assert f"'{k}'" in txt or f'"{k}"' in txt, (idioma, k)
