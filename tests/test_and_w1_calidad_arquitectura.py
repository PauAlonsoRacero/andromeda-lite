"""AND-62/AND-118: reglas de arquitectura ejecutables (scripts/arch_guard.py) y AND-73: diffverify enganchado al CI y a la puerta."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _carga(nombre):
    spec = importlib.util.spec_from_file_location(nombre, RAIZ / "scripts" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = m
    spec.loader.exec_module(m)
    return m


ag = _carga("arch_guard")


def _arbol(tmp_path, archivos: dict[str, str]) -> Path:
    for rel, src in archivos.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
    return tmp_path


def test_codigo_actual_pasa_con_el_baseline_y_no_hay_entradas_obsoletas():
    res = ag.evaluate(RAIZ, ag.load_baseline(ag.BASELINE))
    assert not res["new"], "violación nueva:\n" + "\n".join(ag.formato(h) for h in res["new"])
    assert not res["stale"], f"baseline obsoleto, retíralo: {res['stale']}"
    assert all(e.get("reason") for e in ag.load_baseline(ag.BASELINE)), "cada excepción del baseline lleva motivo"


def test_cli_check_sale_con_cero_en_el_repo():
    r = subprocess.run([sys.executable, "scripts/arch_guard.py", "--check"], cwd=RAIZ, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("rel,src,regla,linea", [
    ("backend/app/routes/nueva.py", "import os\nfrom app.core.executor import execute_specialists\n", "AR-ROUTES-EXECUTOR", 2),
    ("backend/app/routes/nueva.py", "def f():\n    from app.mcp import executor\n", "AR-ROUTES-EXECUTOR", 2),
    ("backend/app/routes/nueva.py", "from ..core.executor_multi import x\n", "AR-ROUTES-EXECUTOR", 1),
    ("backend/app/core/otro.py", "from app.providers.ollama import OllamaProvider\n", "AR-PROVIDER-ADAPTER", 1),
    ("backend/app/core/otro.py", "from app.providers import openai_compat\n", "AR-PROVIDER-ADAPTER", 1),
    ("backend/app/agent/nuevo.py", "def run(registry, n, a, c):\n    return registry.call(n, a, c)\n", "AR-TOOL-POLICY", 2),
    ("backend/app/routes/nueva.py", "def f(self):\n    return self.registry.call('x', {}, None)\n", "AR-ROUTES-TOOLCALL", 2),
])
def test_un_import_o_uso_prohibido_de_fixture_falla_con_archivo_linea_y_solucion(tmp_path, rel, src, regla, linea):
    raiz = _arbol(tmp_path, {rel: src})
    res = ag.evaluate(raiz, [])
    hit = [h for h in res["new"] if h["rule"] == regla]
    assert hit and hit[0]["file"] == rel and hit[0]["line"] == linea, res
    texto = ag.formato(hit[0])
    assert f"{rel}:{linea}:" in texto and ag.ARREGLOS[regla] in texto
    base = tmp_path / "b.json"
    base.write_text("{}", encoding="utf-8")
    assert ag.main(["--check", "--root", str(raiz), "--baseline", str(base)]) == 1


def test_el_baseline_tolera_lo_documentado_pero_no_una_aparicion_extra(tmp_path):
    src = "def a():\n    from app.mcp.executor import X\n\ndef b():\n    from app.mcp.executor import Y\n"
    raiz = _arbol(tmp_path, {"backend/app/routes/r.py": src})
    ent = {"rule": "AR-ROUTES-EXECUTOR", "file": "backend/app/routes/r.py", "target": "app.mcp.executor", "reason": "x"}
    assert len(ag.evaluate(raiz, [ent])["new"]) == 1                  # cupo 1 → la segunda aparición es nueva
    assert not ag.evaluate(raiz, [{**ent, "count": 2}])["new"]
    assert ag.evaluate(_arbol(tmp_path / "v", {"backend/app/routes/r.py": "x = 1\n"}), [ent])["stale"]


def test_usos_legitimos_no_dan_falsos_positivos(tmp_path):
    raiz = _arbol(tmp_path, {
        "backend/app/agent/loop.py": "def go(engine, registry):\n    d = engine.decide('t', {})\n    return registry.call('t', {}, None)\n",
        "backend/app/providers/x.py": "from app.providers.ollama import OllamaProvider\n",
        "backend/app/core/y.py": "from app.providers.registry import provider_for\nfrom app.providers import get_provider\n",
        "backend/app/routes/z.py": "from app.core.workspace import Workspace\n",
        "backend/app/core/w.py": "import threading\nt = threading.Thread()\nt.call = 1\n",
    })
    assert ag.evaluate(raiz, [])["new"] == []


# ── AND-73: diffverify enganchado ───────────────────────────────────────────
def test_ci_ejecuta_diffverify_y_el_guardian_de_arquitectura():
    ci = (RAIZ / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "scripts/diffverify.py tests" in ci
    assert "scripts/arch_guard.py --check" in ci
    assert "tests/test_new97_verificacion_diferencial.py" in ci or "pytest tests/ " in ci


def test_release_gate_incluye_diffverify_y_arquitectura_entre_las_suites():
    rg = _carga("release_gate")
    cmds = {n: " ".join(map(str, c)) for n, c in rg.SUITES}
    assert any("diffverify.py tests" in c for c in cmds.values()), cmds
    assert any("arch_guard.py --check" in c for c in cmds.values()), cmds


def test_diffverify_tests_detecta_una_asercion_quitada_y_acepta_una_prueba_nueva():
    from app.core import diffverify as dv
    viejo = "def test_a():\n    assert f(1) == 2\n    assert f(2) == 3\n"
    quitada = "def test_a():\n    assert f(1) == 2\n"
    assert dv.analyze_test_change(viejo, quitada, "tests/t.py"), "una aserción eliminada debe marcarse"
    assert not dv.analyze_test_change(viejo, viejo + "\ndef test_b():\n    assert f(3) == 4\n", "tests/t.py")


def test_excepciones_de_tests_debilitados_siguen_exigiendo_adr():
    datos = json.loads((RAIZ / "docs" / "dev" / "test-weakening-exceptions.json").read_text(encoding="utf-8"))
    assert all(e.get("adr") for e in datos["exceptions"])
