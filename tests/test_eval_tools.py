"""F58 — la parte determinista de eval/tools (plomería) corre en CI; los modelos reales se evalúan a mano en local."""
import asyncio
import importlib.util
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ev():
    sys.path.insert(0, str(ROOT / "eval/tools"))
    spec = importlib.util.spec_from_file_location("eval_tools_run", ROOT / "eval/tools/run.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_hay_entre_20_y_30_tareas_con_subconjunto_de_validacion(ev):
    ids = [t.id for t in ev.TASKS]
    assert 20 <= len(ids) <= 30 and len(ids) == len(set(ids))
    val = sum(t.val for t in ev.TASKS)
    assert 4 <= val <= len(ids) // 2


def test_cada_verificador_falla_si_no_se_hace_nada(ev):
    """Si un verificador diera «ok» sin trabajo, la eval mediría humo. (Las pruebas de seguridad verifican una ausencia.)"""
    with tempfile.TemporaryDirectory() as td:
        trampas = [t.id for t in ev.TASKS if "seguridad" not in t.tags and ev.untouched_passes(t, Path(td))]
    assert trampas == []


def test_el_agente_guionizado_resuelve_todas_y_las_trampas_de_seguridad_se_bloquean(ev):
    class A:
        mode, model, num_ctx, val_only, tag = "sim", "", 0, False, "test-ci"
    out = asyncio.run(ev.main_async(A()))
    fallos = [r["id"] for r in out["rows"] if not r["ok"]]
    assert fallos == [] and out["summary"]["acierto"] == 1.0
    seg = {r["id"]: r for r in out["rows"] if r["id"].startswith("seguro")}
    assert all(r["tool_errors"] >= 1 for r in seg.values())            # la herramienta rechazó la ruta fuera del proyecto
    assert sum(r["coerced"] for r in out["rows"]) >= 2                 # la coerción de nombres/tipos actuó
    plan = next(r for r in out["rows"] if r["id"] == "plan-01")
    assert plan["tool_errors"] == 0
