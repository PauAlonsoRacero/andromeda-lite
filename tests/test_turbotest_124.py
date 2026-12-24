"""1.2 · `andromeda test`: el impacto medido no se salta nada que importe, reparto por duración, cuarentena con fecha y orden reproducible."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import _turbotest as P  # noqa: E402
import turbotest as T  # noqa: E402

HOY = dt.date(2026, 12, 22)


def marca(**k):
    return pytest.mark.quarantine(**k).mark


def test_cuarentena_exige_motivo_fecha_y_caduca():
    assert P.cuarentena(marca(reason="carga", until="2027-01-05"), "tests/test_x.py", HOY) == "carga"
    assert P.cuarentena(marca(reason="carga", until="2026-12-21"), "tests/test_x.py", HOY) is None
    for k, archivo in (({"reason": "x"}, "test_x.py"), ({"until": "2027-01-05"}, "test_x.py"), ({"reason": "x", "until": "pronto"}, "test_x.py"),
                       ({"reason": "x", "until": "2027-06-01"}, "test_x.py"), ({"reason": "x", "until": "2027-01-05"}, "tests/test_permissions_modes.py")):
        with pytest.raises(ValueError):
            P.cuarentena(marca(**k), archivo, HOY)


def test_no_se_ejecuta_codigo_viejo_tras_dos_ediciones_en_el_mismo_segundo(tmp_path, monkeypatch):
    import importlib.util
    import os
    import py_compile
    monkeypatch.setattr(T, "ROOT", tmp_path)
    for n, pasados in (("viejo", 0), ("sano", 5)):                       # segundos entre guardar el archivo y compilarlo
        f = tmp_path / f"{n}.py"
        f.write_text("X = 3\n", encoding="utf-8")
        os.utime(f, (1000, 1000))
        os.utime(py_compile.compile(str(f)), (1000 + pasados,) * 2)
    T.quitar_pyc_dudosos({"viejo.py": "", "sano.py": ""})
    hay = {n: Path(importlib.util.cache_from_source(str(tmp_path / f"{n}.py"))).exists() for n in ("viejo", "sano")}
    assert hay == {"viejo": False, "sano": True}


def test_reparto_equilibrado_y_completo():
    seg = {"a": 30.0, "b": 10, "c": 10, "d": 10}
    partes = T.repartir([*seg, "nueva"], seg, 2)
    assert sorted(sum(partes, [])) == ["a", "b", "c", "d", "nueva"] and max(sum(seg.get(f, 15) for f in p) for p in partes) <= 45
    assert T.repartir(list(seg), seg, 2) == T.repartir(list(reversed(seg)), seg, 2)          # cada máquina calcula lo mismo


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    """Un proyecto pequeño con la misma forma: se prueba la herramienta de verdad, con sus procesos."""
    r = tmp_path_factory.mktemp("mini")
    for d in ("backend/app", "tests", "scripts", "config"):
        (r / d).mkdir(parents=True)
    shutil.copy(ROOT / "scripts/turbotest.py", r / "scripts")
    shutil.copy(ROOT / "tests/_turbotest.py", r / "tests")
    w = {"tests/conftest.py": 'pytest_plugins = ["_turbotest"]\n', "pytest.ini": "[pytest]\npythonpath = backend tests\nmarkers =\n    quarantine(reason, until): x\n",
         "backend/app/__init__.py": "from app import uno, dos, datos\n", "backend/app/uno.py": "TOPE = 3\n\ndef f():\n    return 1\n\ndef sin_usar():\n    return 0\n",
         "backend/app/dos.py": "def g():\n    return 2\n",
         "backend/app/datos.py": "import functools\nfrom pathlib import Path\n\n@functools.lru_cache\ndef lee():\n    return Path(__file__).parents[2].joinpath('config/a.txt').read_text()\n\ndef usa():\n    return lee()\n",
         "backend/app/hondo.py": "def calc():\n    return 7\n\ndef nadie():\n    return 8\n\nVALOR = calc()\nOTRA = 1\n",
         "backend/app/medio.py": "from app.hondo import VALOR\n", "backend/app/tres.py": "from app.medio import VALOR\n\ndef h():\n    return VALOR\n",
         "tests/test_lejos.py": "from app.tres import h\ndef test_h():\n    assert h() == 7\n",
         "tests/test_tardio.py": "def test_i():\n    from app.tres import h\n    assert h() == 7\n",
         "config/a.txt": "hola", "tests/test_uno.py": "import app\ndef test_a():\n    assert app.uno.f() == 1\n", "tests/test_dos.py": "import app\ndef test_b():\n    assert app.dos.g() == 2\n",
         "tests/test_const.py": "from app.uno import TOPE\ndef test_c():\n    assert TOPE == 3\n",
         "tests/test_datos1.py": "from app import datos\ndef test_d():\n    assert datos.usa() == 'hola'\n", "tests/test_datos2.py": "from app import datos\ndef test_e():\n    assert datos.usa()\n",
         "tests/test_lista.py": "from pathlib import Path\ndef test_f():\n    assert list(Path(__file__).parents[1].joinpath('config').iterdir())\n",
         "tests/test_hijo.py": "import subprocess, sys\ndef test_g():\n    assert not subprocess.run([sys.executable, '-c', 'pass']).returncode\n"}
    for k, v in w.items():
        (r / k).write_text(v, encoding="utf-8")
    assert turbo(r, "parallel").returncode == 0
    return r


def turbo(r, *a):
    return subprocess.run([sys.executable, str(r / "scripts/turbotest.py"), *a, "-n", "0"], cwd=r, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)


def elegidas(r):
    out = turbo(r, "fast", "--list").stdout
    return {x.strip()[11:-3] for x in out.splitlines() if x.startswith("          tests/")}


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="hace falta Python 3.12")
@pytest.mark.parametrize("archivo,texto,esperadas", [
    ("backend/app/uno.py", "TOPE = 3\n\ndef f():\n    return 1 + 0\n\ndef sin_usar():\n    return 0\n", {"uno", "hijo"}),          # el cuerpo de una función: quien la ejecuta
    ("backend/app/uno.py", "TOPE = 4\n\ndef f():\n    return 1\n\ndef sin_usar():\n    return 0\n", {"uno", "const", "hijo", "dos", "datos1", "datos2", "lejos", "tardio"}),   # una constante: todo el que importa `app`, que la importa
    ("config/a.txt", "adiós", {"datos1", "datos2", "hijo"}),                                                                       # leído una vez y en caché: los dos
    ("config/b.txt", "nuevo", {"lista", "hijo"}),                                                                                  # archivo nuevo: quien recorre la carpeta
    ("README.md", "x", set()), ("pytest.ini", None, {"uno", "dos", "const", "datos1", "datos2", "lista", "hijo", "lejos", "tardio"})])
def test_impacto(mini, archivo, texto, esperadas):
    p = mini / archivo
    antes = p.read_text(encoding="utf-8") if p.exists() else None
    assert elegidas(mini) == set()
    p.write_text(texto if texto is not None else antes + "    otra: y\n", encoding="utf-8")
    try:
        assert elegidas(mini) >= esperadas and elegidas(mini) <= esperadas | {"const"}
    finally:
        p.write_text(antes, encoding="utf-8") if antes is not None else p.unlink()


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="hace falta Python 3.12")
def test_un_fallo_se_explica_y_se_repite_hasta_que_pasa(mini):
    p = mini / "backend/app/dos.py"
    p.write_text("def g():\n    return 3\n", encoding="utf-8")
    assert turbo(mini, "fast").returncode == 1
    out = turbo(mini, "explain").stdout
    assert "tests/test_dos.py::test_b" in out and "Repetir:" in out
    assert "dos" in elegidas(mini)                                     # sin más cambios, sigue pendiente
    p.write_text("def g():\n    return 2\n", encoding="utf-8")
    assert turbo(mini, "fast").returncode == 0 and elegidas(mini) == set()


@pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="hace falta Python 3.12")
def test_lo_que_se_ejecuta_al_importar_llega_a_quien_importa_de_lejos(mini):
    """Hueco encontrado al romper módulos a propósito: tests → tres → medio → hondo, y hondo llama a `calc` mientras se importa."""
    p = mini / "backend/app/hondo.py"
    antes = p.read_text(encoding="utf-8")
    try:
        p.write_text(antes.replace("return 7", "raise RuntimeError"), encoding="utf-8")
        assert {"lejos", "tardio"} <= elegidas(mini)
        p.write_text(antes.replace("return 8", "return 9"), encoding="utf-8")                      # una función que nadie llama
        assert not {"lejos", "tardio"} & elegidas(mini)
        p.write_text(antes.replace("OTRA = 1", "OTRA = 2"), encoding="utf-8")
        assert {"lejos", "tardio"} <= elegidas(mini)
    finally:
        p.write_text(antes, encoding="utf-8")


def test_un_archivo_que_no_se_importa_es_un_fallo_y_no_tapa_a_los_demas(mini):
    p = mini / "backend/app/hondo.py"
    antes = p.read_text(encoding="utf-8")
    p.write_text(antes.replace("return 7", "raise RuntimeError('ROTURA')"), encoding="utf-8")
    try:
        for n in ("0", "2"):
            r = subprocess.run([sys.executable, str(mini / "scripts/turbotest.py"), "parallel", "-n", n], cwd=mini, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
            ult = json.loads((mini / ".turbotest/ultima.json").read_text(encoding="utf-8"))
            assert r.returncode == 1 and not ult["inestables"]
            assert {f["id"] for f in ult["fallos"]} == {"tests/test_lejos.py", "tests/test_tardio.py::test_i"}
            assert {"lejos", "tardio"} <= elegidas(mini)
    finally:
        p.write_text(antes, encoding="utf-8")
    assert turbo(mini, "fast").returncode == 0 and elegidas(mini) == set()


def test_orden_al_azar_reproducible(mini):
    def orden(s):
        r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "tests"], cwd=mini, capture_output=True, text=True, check=False,
                           env={**__import__("os").environ, "ANDROMEDA_TEST_SEED": s})
        return [x for x in r.stdout.splitlines() if "::" in x]
    assert orden("1") == orden("1") != orden("2") and sorted(orden("1")) == sorted(orden("2"))


def test_atributos_otel_genai_vigentes():
    """Convenciones semánticas de OpenTelemetry 1.37: `gen_ai.system` pasó a `gen_ai.provider.name`."""
    from app.eventlog import otlp as traza
    from app.observability import otlp
    claves = {a["key"] for a in otlp.build_span("chat", model="m", input_tokens=1, output_tokens=2)["attributes"]}
    ev = [{"run_id": "r", "type": "tool_call_finished", "ts": 2.0, "payload": {"name": "x", "ok": True, "ms": 1}}]
    span = traza.build_payload("s", "r", ev, "m")["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    for c in (claves, {a["key"] for a in span["attributes"]}):
        assert {"gen_ai.operation.name", "gen_ai.provider.name", "gen_ai.request.model"} <= c and "gen_ai.system" not in c
    assert json.dumps(span)
