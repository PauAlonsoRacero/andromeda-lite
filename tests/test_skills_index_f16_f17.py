"""F17 — cargar skills no escribe en el árbol versionado. F16 — el CI no esconde fallos."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_f17_cargar_skills_no_crea_el_indice_en_disco(tmp_path):
    from app.skills.loader import SkillRegistry
    origen = ROOT / "config" / "skills"
    destino = tmp_path / "skills"
    shutil.copytree(origen, destino, ignore=shutil.ignore_patterns(".skills_index.json"))
    reg = SkillRegistry(destino)
    reg.reload()
    assert reg.skills, "no se cargó ninguna skill"
    assert not (destino / ".skills_index.json").exists()


def test_f17_el_indice_ya_no_esta_en_el_arbol_ni_se_versiona():
    assert not (ROOT / "config" / "skills" / ".skills_index.json").exists()
    assert ".skills_index.json" in (ROOT / ".gitignore").read_text(encoding="utf-8")


def test_f17_bm25_sin_persistencia_no_toca_el_disco(tmp_path):
    from app.rag.bm25 import BM25Index
    ruta = tmp_path / "i.json"
    idx = BM25Index(ruta, persist=False)
    idx.add_document("a", "hola mundo texto de prueba")
    assert not ruta.exists()
    assert BM25Index(ruta).chunks == []        # y el modo normal sigue persistiendo
    idx2 = BM25Index(ruta)
    idx2.add_document("a", "hola mundo texto de prueba")
    assert ruta.exists()


def test_f16_ningun_paso_de_calidad_o_seguridad_termina_con_or_true():
    herramientas = ("ruff check", "bandit ", "pip-audit", "npm audit")
    for linea in CI.splitlines():
        if any(h in linea for h in herramientas):
            assert "|| true" not in linea, linea
    bloque_ruff = CI.split("Ruff lint", 1)[1].split("# ──", 1)[0]
    assert "continue-on-error: true" not in bloque_ruff


def test_f16_ruff_pasa_con_la_configuracion_del_repo():
    ruff = shutil.which("ruff")
    if not ruff:
        pytest.skip("ruff no instalado")
    r = subprocess.run([ruff, "check", "backend/", "cli/", "scripts/"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:]
