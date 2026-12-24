"""V2-CI-01/02/03 (maestro ver4.2): el workflow de CI sigue las reglas sin ejecutarse aquí (se valida el YAML y el script del
resumen). Nada de continue-on-error ni umbrales rebajados."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[1]
CI = RAIZ / ".github/workflows/ci.yml"


@pytest.fixture(scope="module")
def ci():
    return yaml.safe_load(CI.read_text(encoding="utf-8"))


def _on(ci):
    return ci.get("on") or ci.get(True)         # YAML 1.1 interpreta `on:` como True


# ── V2-CI-01 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_disparadores_incluyen_beta_y_manual_sin_publicar(ci):
    on = _on(ci)
    assert "beta-*" in on["push"]["branches"] and "main" in on["push"]["branches"]
    assert "beta-*" in on["pull_request"]["branches"] and "main" in on["pull_request"]["branches"]
    assert "workflow_dispatch" in on
    assert ci["permissions"] == {"contents": "read"}                       # el CI no publica ni escribe
    texto = CI.read_text(encoding="utf-8")
    for prohibido in ("gh release", "twine upload", "npm publish", "docker push", "contents: write"):
        assert prohibido not in texto


def test_el_resumen_depende_de_todos_los_trabajos(ci):
    otros = {k for k in ci["jobs"] if k != "summary"}
    assert set(ci["jobs"]["summary"]["needs"]) == otros
    assert str(ci["jobs"]["summary"].get("if")).strip() == "always()"


def test_nada_de_continue_on_error_ni_umbrales_rebajados():
    texto = CI.read_text(encoding="utf-8")
    assert "continue-on-error" not in texto
    assert "--cov-fail-under=80" in texto


def _resumen(needs: dict):
    env = {**os.environ, "NEEDS_JSON": json.dumps(needs)}
    return subprocess.run([sys.executable, str(RAIZ / "scripts/ci_summary.py")], env=env, capture_output=True, text=True)


def test_resumen_solo_pasa_con_todo_success():
    ok = {k: {"result": "success"} for k in ("test-backend", "lint", "docs")}
    assert _resumen(ok).returncode == 0
    for malo in ("failure", "cancelled", "skipped"):
        r = _resumen({**ok, "docs": {"result": malo}})
        assert r.returncode == 1 and "docs" in (r.stdout + r.stderr), malo


def test_resumen_sin_entrada_falla_cerrado():
    r = subprocess.run([sys.executable, str(RAIZ / "scripts/ci_summary.py")], env={k: v for k, v in os.environ.items() if k != "NEEDS_JSON"},
                       capture_output=True, text=True)
    assert r.returncode == 1


def test_el_paso_del_resumen_usa_el_script(ci):
    pasos = ci["jobs"]["summary"]["steps"]
    assert any("scripts/ci_summary.py" in (p.get("run") or "") and "toJSON(needs)" in str(p.get("env", {})) for p in pasos)


# ── V2-CI-02 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_artefactos_unicos_por_combinacion_de_la_matriz(ci):
    job = ci["jobs"]["test-backend"]
    incluidos = job["strategy"]["matrix"]["include"]
    ids = [m["artifact"] for m in incluidos]
    assert len(ids) == len(set(ids)), ids
    assert sum(1 for m in incluidos if m["os"] == "ubuntu-latest") >= 2                  # el caso que chocaba
    subidas = [p for p in job["steps"] if str(p.get("uses", "")).startswith("actions/upload-artifact")]
    assert len(subidas) == 2
    nombres = [p["with"]["name"] for p in subidas]
    assert len(set(nombres)) == 2 and all("matrix.artifact" in n for n in nombres)
    # renderizado por combinación: ningún nombre se repite
    todos = {n.replace("${{ matrix.artifact }}", m["artifact"]) for n in nombres for m in incluidos}
    assert len(todos) == len(nombres) * len(incluidos)


# ── V2-CI-03 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_bandit_sale_del_lock_no_de_pip_install_suelto():
    texto = CI.read_text(encoding="utf-8")
    assert "pip install bandit" not in texto
    lock = (RAIZ / "backend/locks/dev-linux.txt").read_text(encoding="utf-8")
    assert "\nbandit==" in "\n" + lock


def test_ruff_cubre_tests_y_eval(ci):
    pasos = ci["jobs"]["lint"]["steps"]
    ruff = [p for p in pasos if "ruff check" in (p.get("run") or "")]
    assert ruff and all(d in ruff[0]["run"] for d in ("backend/", "cli/", "scripts/", "tests/", "eval/"))


def test_coverage_local_fuera_del_indice_y_ignorado():
    gi = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".coverage" in gi
    try:
        tracked = subprocess.run(["git", "ls-files", ".coverage"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("sin git")
    assert tracked == ""
