"""Un patrón de .gitignore demasiado amplio (p. ej. `models/`) dejó fuera `backend/app/models` del repositorio y el .app empaquetado
no arrancaba (`No module named 'app.models'`). Esta prueba exige que NINGÚN archivo fuente de backend/ ni de frontend/src quede ignorado."""
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("git") is None, reason="requiere git")
def test_ningun_fuente_queda_ignorado():
    fuentes = [p.relative_to(ROOT).as_posix() for base in ("backend/app", "backend/main.py", "frontend/src", "scripts", "tests")
               for p in ((ROOT / base).rglob("*") if (ROOT / base).is_dir() else [ROOT / base])
               if p.is_file() and p.suffix in {".py", ".js", ".jsx", ".css", ".json", ".mjs"} and "__pycache__" not in p.parts and "node_modules" not in p.parts]
    assert fuentes
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)  # nosec B603 B607
        (tmp / ".gitignore").write_text((ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
        for f in fuentes:
            (tmp / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp / f).write_text("", encoding="utf-8")
        r = subprocess.run(["git", "check-ignore", "--stdin"], cwd=tmp, input="\n".join(fuentes).encode(), capture_output=True)  # nosec B603 B607
        ignorados = [x for x in r.stdout.decode().splitlines() if x]
    assert not ignorados, f".gitignore oculta código fuente: {ignorados[:10]}"


@pytest.mark.skipif(shutil.which("git") is None, reason="requiere git")
def test_las_fuentes_de_la_calibracion_mod03_no_quedan_ignoradas():
    """config/models_default_calibrated.json cita archivos de eval/results/; si .gitignore los oculta, la calibración versionada
    no se puede comprobar en una copia limpia (pasó con `eval/results/` entero ignorado)."""
    import json
    citadas = [f"eval/results/{f['archivo']}" for f in json.loads((ROOT / "config/models_default_calibrated.json").read_text(encoding="utf-8"))["fuentes"]]
    assert citadas
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)  # nosec B603 B607
        (tmp / ".gitignore").write_text((ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
        for f in citadas + ["eval/results/otro-resultado-local.json"]:
            (tmp / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp / f).write_text("", encoding="utf-8")
        r = subprocess.run(["git", "check-ignore", "--stdin"], cwd=tmp, input="\n".join(citadas + ["eval/results/otro-resultado-local.json"]).encode(),
                           capture_output=True)  # nosec B603 B607
        ignorados = [x for x in r.stdout.decode().splitlines() if x]
    assert ignorados == ["eval/results/otro-resultado-local.json"], f"fuentes de calibración ignoradas: {ignorados}"
