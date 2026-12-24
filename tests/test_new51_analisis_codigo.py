"""NEW-51 — Análisis de datos con acciones expresadas como código (agent/code_analysis.py sobre el ejecutor aislado de P46).

Aceptación: el análisis se reproduce desde el artefacto; un script que intenta red o salir del directorio falla; los resultados se
comparan con una verificación sencilla independiente. Sin modelos: los scripts los escribe el test.
"""
import asyncio
import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="los límites POSIX del ejecutor se prueban en macOS/Linux")

CSV = b"mes,ventas\nene,10\nfeb,12.5\nmar,7.5\n"
SUMA = ("import csv, json\nfilas = list(csv.DictReader(open('inputs/ventas.csv')))\n"
        "print('filas', len(filas))\nprint(json.dumps({'total': sum(float(f['ventas']) for f in filas)}))\n")


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path / "datos"


def _run(script, inputs=None, check=None, sandbox=False):
    from app.agent import code_analysis as ca
    return asyncio.run(ca.run_analysis(script, inputs or {"ventas.csv": CSV}, check=check, use_os_sandbox=sandbox))


def test_analisis_guarda_artefacto_reproducible_y_verificado(datos):
    from app.agent import code_analysis as ca
    m = _run(SUMA, check={"kind": "sum", "input": "ventas.csv", "column": "ventas", "field": "total"}, sandbox=True)
    assert m["run"]["ok"], m["run"]["error"]
    assert m["verification"]["status"] == "match" and m["verification"]["expected"] == 30.0
    d = datos / "analyses" / m["id"]
    assert (d / "script.py").read_text() == SUMA and (d / "inputs/ventas.csv").read_bytes() == CSV
    man = json.loads((d / "manifest.json").read_text())
    assert man["inputs"][0]["sha256"] and man["limits"]["network"] is False and man["run"]["output"].startswith("filas 3")
    r = asyncio.run(ca.reproduce(m["id"]))
    assert r["reproduced"] and r["verification"]["status"] == "match"
    # Reproducible también fuera de Andromeda, con lo que hay en la carpeta del artefacto:
    import subprocess
    import sys
    p = subprocess.run([sys.executable, "-I", "script.py"], cwd=d, capture_output=True, text=True, timeout=30)
    assert p.stdout == man["run"]["output"]


def test_comprobacion_independiente_detecta_un_resultado_falso(datos):
    m = _run("print('{\"total\": 99}')", check={"kind": "sum", "input": "ventas.csv", "column": "ventas", "field": "total"})
    assert m["run"]["ok"] and m["verification"]["status"] == "mismatch" and m["verification"]["got"] == 99
    m = _run("print('sin json')", check={"kind": "count", "input": "ventas.csv", "field": "n"})
    assert m["verification"]["status"] == "no_result"
    m = _run("import json; print(json.dumps({'n': 3}))", check={"kind": "count", "input": "ventas.csv", "field": "n"})
    assert m["verification"]["status"] == "match"


@pytest.mark.parametrize("script", [
    "import socket\ns = socket.socket()\ns.connect(('127.0.0.1', 9))\nprint('conectado')",
    "import urllib.request\nprint(urllib.request.urlopen('http://127.0.0.1:9').read())",
])
def test_red_falla(datos, script):
    m = _run(script)
    assert not m["run"]["ok"] and "conectado" not in m["run"]["output"]


@pytest.mark.parametrize("script", [
    "print(open('/etc/hostname').read())",
    "print(open('../../secreto.txt').read())",
    "open('/tmp/andromeda-new51-fuera.txt', 'w').write('x')",   # ~ es el propio temporal (HOME aislado): se prueba fuera de él
    "import subprocess; subprocess.run(['ls', '/'])",
])
def test_salir_del_directorio_falla(datos, tmp_path, script):
    (tmp_path / "secreto.txt").write_text("CLAVE")
    m = _run("import os\n" + script)
    assert not m["run"]["ok"] and "CLAVE" not in m["run"]["output"]
    assert not Path("/tmp/andromeda-new51-fuera.txt").exists()


def test_artefacto_manipulado_no_se_reproduce(datos):
    from app.agent import code_analysis as ca
    m = _run(SUMA)
    (datos / "analyses" / m["id"] / "inputs/ventas.csv").write_bytes(CSV + b"abr,1000\n")
    with pytest.raises(ca.AnalysisError) as e:
        asyncio.run(ca.reproduce(m["id"]))
    assert e.value.key == "analysis_tampered"
    with pytest.raises(ca.AnalysisError):
        _run("")
    with pytest.raises(ca.AnalysisError):
        _run("print(1)", inputs={"../x": b""})


def test_herramienta_con_los_mismos_permisos_que_una_ejecucion(datos, tmp_path):
    from app.agent.permissions import PermissionEngine
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext, ToolError
    from app.core.workspace import Workspace
    assert build_registry().get("run_analysis") is None                 # sin activar la ejecución no existe
    reg = build_registry(run_command=True)
    w = tmp_path / "proy"
    w.mkdir()
    (w / "ventas.csv").write_bytes(CSV)
    eng = PermissionEngine(reg, Workspace(w))
    d = eng.decide("run_analysis", {"script": SUMA, "inputs": ["ventas.csv"]})
    assert d.action == "ask" and "csv.DictReader" in d.reason and "ventas.csv" in d.reason   # el usuario ve el código y las entradas
    assert PermissionEngine(reg, Workspace(w), mode="accept_edits").decide("run_analysis", {"script": "x"}).action == "ask"
    assert PermissionEngine(reg, Workspace(w), mode="plan").decide("run_analysis", {"script": "x"}).action == "deny"
    ctx = ToolContext(Workspace(w))
    out = reg.get("run_analysis").handler(ctx, {"script": SUMA, "inputs": ["ventas.csv"],
                                                "check": {"kind": "sum", "input": "ventas.csv", "column": "ventas", "field": "total"}})
    assert "comprobación independiente: match" in out and "Artefacto reproducible: analyses/an-" in out
    with pytest.raises(ToolError):
        reg.get("run_analysis").handler(ctx, {"script": SUMA, "inputs": ["../fuera.csv"]})


def test_rutas_http(datos):
    from fastapi.testclient import TestClient
    from app import create_app
    m = _run(SUMA)
    cl = TestClient(create_app())
    assert any(a["id"] == m["id"] for a in cl.get("/api/analyses").json()["analyses"])
    a = cl.get(f"/api/analyses/{m['id']}").json()["analysis"]
    assert a["script_text"] == SUMA and a["run"]["output"] == m["run"]["output"]
    r = cl.post(f"/api/analyses/{m['id']}/reproduce")
    assert r.status_code == 200 and r.json()["result"]["reproduced"]
    assert cl.get("/api/analyses/an-000000000000").status_code == 404
    assert cl.post("/api/analyses/nada/reproduce").json()["error_key"] == "err.analysis_not_found"


def test_claves_de_error_en_los_seis_idiomas():
    import re
    raiz = Path(__file__).resolve().parents[1]
    src = (raiz / "backend/app/agent/code_analysis.py").read_text(encoding="utf-8")
    claves = {"err." + k for k in re.findall(r'"(analysis_[a-z_]+)"', src)}
    assert len(claves) >= 6
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (raiz / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        for k in claves:
            assert f"'{k}'" in txt, (lang, k)
