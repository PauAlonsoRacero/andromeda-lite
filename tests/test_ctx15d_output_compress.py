"""CTX-15D-2: compresor de salidas de comandos tipo rtk (agent/output_compress.py) y su enganche en run_command."""
from types import SimpleNamespace

import pytest

from app.agent import output_compress as oc


@pytest.fixture(autouse=True)
def _limpio(monkeypatch, tmp_path):
    monkeypatch.delenv("ANDROMEDA_OUTPUT_COMPRESS", raising=False)
    monkeypatch.setenv("ANDROMEDA_ARCHIVE_PERSIST", "0")
    oc.reset_gain()


def _ctx():
    return SimpleNamespace(extra={}, workspace=None)


PYTEST_OK = "\n".join(["============================= test session starts =============================="]
                      + [f"tests/test_m{i}.py ....................                                  [{i}%]" for i in range(60)]
                      + ["============================= 1200 passed in 12.34s ============================="])

PYTEST_FAIL = "\n".join(["============================= test session starts =============================="]
                        + [f"tests/test_m{i}.py ....................                                  [{i}%]" for i in range(60)]
                        + ["=================================== FAILURES ===================================",
                           "________________________________ test_iva ________________________________",
                           "    def test_iva():", ">       assert calcular_iva(100) == 21", "E       assert 20 == 21",
                           "tests/test_iva.py:7: AssertionError",
                           "=========================== short test summary info ============================",
                           "FAILED tests/test_iva.py::test_iva - assert 20 == 21",
                           "========================= 1 failed, 1199 passed in 12.34s ========================="])


def test_pytest_en_verde_queda_en_el_resumen():
    c = oc.compress(["python", "-m", "pytest", "-q"], PYTEST_OK, 0)
    assert c.filter == "tests" and "1200 passed" in c.text and c.out_chars < c.raw_chars * 0.1


def test_pytest_con_fallo_conserva_el_fallo_y_el_resumen():
    c = oc.compress(["pytest"], PYTEST_FAIL, 1)
    for needle in ("test_iva", "assert 20 == 21", "FAILED tests/test_iva.py::test_iva", "1 failed, 1199 passed"):
        assert needle in c.text
    assert c.out_chars < c.raw_chars / 3


def test_git_status_agrupa():
    out = "On branch main\nChanges not staged for commit:\n  (use \"git add <file>...\" to update)\n" + \
        "".join(f"\tmodified:   backend/app/m{i}.py\n" for i in range(40)) + "\nUntracked files:\n  (use \"git add\")\n" + \
        "".join(f"\tnuevo{i}.txt\n" for i in range(5))
    c = oc.compress(["git", "status"], out, 0)
    assert c.filter == "git-status" and "On branch main" in c.text and "modified (40)" in c.text and "nuevo4.txt" in c.text


def test_grep_agrupa_por_archivo_y_corta_lineas():
    out = "\n".join(f"src/a{i % 3}.py:{i}:    x = calcular_iva({i}) " + "y" * 400 for i in range(30))
    c = oc.compress(["rg", "calcular_iva"], out, 0)
    assert c.filter == "busqueda" and "30 coincidencias en 3 archivo(s)" in c.text and "… +5" in c.text


def test_lint_agrupa_por_regla():
    out = "\n".join(f"app/m{i}.py:{i}:80: E501 Line too long (120 > 100)" for i in range(30)) + "\nFound 30 errors."
    c = oc.compress(["ruff", "check", "."], out, 1)
    assert c.filter == "lint" and "E501 ×30" in c.text


def test_instalacion_sin_progreso():
    out = "\n".join([f"Collecting paquete{i}\n  Downloading paquete{i}-1.0.whl (120 kB)" for i in range(30)]
                    + ["Successfully installed paquete0 paquete1"])
    c = oc.compress(["pip", "install", "-r", "req.txt"], out, 0)
    assert "Successfully installed" in c.text and "Collecting" not in c.text


def test_limpieza_sin_perdida_ansi_progreso_y_repetidas():
    out = "\x1b[32mok\x1b[0m\n" + "Descargando 10%\rDescargando 50%\rDescargando 100%\n" + "misma línea\n" * 300 + "fin"
    assert oc.clean(out) == "ok\nmisma línea  [×300]\nfin"


def test_fallo_generico_conserva_errores_del_medio():
    lines = [f"paso {i}" for i in range(200)]
    lines[100] = "ERROR: no se encontró libfoo"
    c = oc.compress(["make"], "\n".join(lines), 2)
    assert c.filter == "generico" and "no se encontró libfoo" in c.text and "paso 0" in c.text and "paso 199" in c.text


def test_nunca_peor_y_salidas_cortas_intactas():
    assert oc.compress(["git", "status"], "On branch main\nnothing to commit", 0).text == "On branch main\nnothing to commit"
    distinto = "\n".join(f"{i} {'abcdefghij' * 3}" for i in range(30))        # nada que ganar con ningún filtro
    assert oc.compress(["echo"], distinto, 0).text == distinto


def test_filtro_que_falla_no_bloquea(monkeypatch):
    monkeypatch.setattr(oc, "_tests", lambda *a: 1 / 0)
    assert oc.compress(["pytest"], PYTEST_OK, 0).text == PYTEST_OK


def test_interruptor_y_raw(monkeypatch):
    ctx = _ctx()
    assert oc.for_model(["pytest"], PYTEST_OK, 0, ctx, raw=True) == PYTEST_OK
    monkeypatch.setenv("ANDROMEDA_OUTPUT_COMPRESS", "0")
    assert oc.for_model(["pytest"], PYTEST_OK, 0, ctx) == PYTEST_OK


def test_para_el_modelo_archiva_la_completa_y_da_el_id():
    from app.agent.tools import _read_tool_result
    ctx = _ctx()
    txt = oc.for_model(["pytest"], PYTEST_OK, 0, ctx)
    assert "read_tool_result(id=\"r1\")" in txt and "1200 passed" in txt
    assert _read_tool_result(ctx, {"id": "r1", "limit": 100000}) .startswith(PYTEST_OK[:200])
    g = oc.gain_report()
    assert g["by_filter"]["tests"]["calls"] == 1 and g["saved_pct"] > 80


def test_sin_archivo_solo_limpieza_sin_perdida():
    rep = "línea igual\n" * 200 + PYTEST_OK
    txt = oc.for_model(["pytest"], rep, 0, None)
    assert txt == "línea igual  [×200]\n" + PYTEST_OK               # sin ctx no hay dónde archivar: solo se quita lo redundante


def test_run_command_compacta(monkeypatch, tmp_path):
    from app.agent import commands
    from app.core.workspace import Workspace

    async def fake(argv, ctx):
        return 0, PYTEST_OK, False
    monkeypatch.setattr(commands, "_run_cancellable", fake)
    ctx = SimpleNamespace(extra={}, workspace=Workspace(tmp_path))
    out = commands._handler_raw(ctx, {"command": "pytest -q"})
    assert out.startswith("código de salida 0") and "salida compactada" in out and len(out) < len(PYTEST_OK) / 3
    out_raw = commands._handler_raw(ctx, {"command": "pytest -q", "raw": True})
    assert out_raw.endswith(PYTEST_OK)


def test_lint_formato_full_de_ruff():
    bloque = "E501 Line too long (127 > 120)\n --> app/m{i}.py:4:121\n  |\n3 | texto largo\n4 | más texto\n  |\n\n"
    out = "".join(bloque.format(i=i) for i in range(20)) + "Found 20 errors.\n"
    c = oc.compress(["ruff", "check", "."], out, 1)
    assert c.filter == "lint" and "E501 ×20" in c.text and "(+8)" in c.text
    assert "texto largo" not in c.text
