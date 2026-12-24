"""Rendimiento de la base (24-dic): lo que se recuerda entre turnos da el mismo resultado que calcularlo de nuevo."""
import gc
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import pytest
import yaml

from app.capabilities import install_suggest as sug
from app.core.bm25 import fold
from app.platform_support.fastyaml import safe_load

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("texto", ["", None, "PLAIN Ascii 123", "Canción ÑANDÚ", "ﬁn ① Ⅳ", "中文 Straße", "a\u0301b\x00\n"])
def test_fold_da_lo_mismo_que_quitar_los_acentos_letra_a_letra(texto):
    directo = "".join(c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c)).lower()
    assert fold(texto) == directo


def _plugins(tmp_path):
    raiz = tmp_path / "plugins"
    skill = raiz / "ventas" / "skills" / "informe-ventas"
    skill.mkdir(parents=True)
    (raiz / "ventas" / "plugin.yaml").write_text("id: ventas\nname: Ventas\ndescription: Panel comercial\nenabled: false\n", encoding="utf-8")
    (skill / "SKILL.md").write_text("---\nname: informe-ventas\ndescription: Prepara facturas trimestrales\n---\nx\n", encoding="utf-8")
    return raiz, skill / "SKILL.md"


def test_la_descripcion_de_una_skill_se_relee_si_cambia(tmp_path):
    raiz, archivo = _plugins(tmp_path)
    carpeta = str(raiz / "ventas")
    assert sug._skill_desc(carpeta, "informe-ventas") == "Prepara facturas trimestrales"
    archivo.write_text("---\nname: informe-ventas\ndescription: Prepara presupuestos anuales y avisa\n---\nx\n", encoding="utf-8")
    assert sug._skill_desc(carpeta, "informe-ventas") == "Prepara presupuestos anuales y avisa"
    archivo.unlink()
    assert sug._skill_desc(carpeta, "informe-ventas") == ""


def test_la_cuarentena_se_relee_si_cambia(tmp_path):
    marca = tmp_path / ".claude-plugin" / "andromeda.json"
    marca.parent.mkdir()
    marca.write_text('{"quarantine": true}', encoding="utf-8")
    assert sug._quarantined({"dir": str(tmp_path)})
    marca.write_text('{"quarantine": false}', encoding="utf-8")
    assert not sug._quarantined({"dir": str(tmp_path)})
    marca.write_text("roto", encoding="utf-8")
    assert not sug._quarantined({"dir": str(tmp_path)})


def test_el_catalogo_no_se_analiza_otra_vez_y_el_mensaje_no_se_guarda(monkeypatch):
    cands = [sug.Candidate("plugin", f"p{i}", f"Nombre {i}", f"descripcion unica{i}", "palabras clave", (), (), (), "", "x") for i in range(5)]
    sug._catalog_stems.cache_clear()
    sug.detect("mensaje secretisimo", cands)
    vistos = []
    original = sug._stems
    monkeypatch.setattr(sug, "_stems", lambda t: vistos.append(t) or original(t))
    antes = sug._catalog_stems.cache_info().currsize
    sug.detect("mensaje secretisimo", cands)
    assert "mensaje secretisimo" in vistos and not any("descripcion" in t for t in vistos)
    assert sug._catalog_stems.cache_info().currsize == antes == 2 * len(cands)      # solo textos del catálogo


def test_la_matriz_de_permisos_no_cambia_al_compartir_la_carpeta():
    from app.agent.permissions import PermissionEngine
    from app.control_plane import permission_matrix as pm
    from app.core.workspace import Workspace
    reg = pm.registro_completo()
    filas = pm.calcular(reg)
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "nota.txt").write_text("x", encoding="utf-8")
        for fila in filas:
            for modo in pm.MODOS:
                suelto = PermissionEngine(reg, Workspace(root=Path(d)), mode=modo).decide(fila["tool"], dict(pm.ARGS_NEUTROS)).action
                assert fila[modo] == suelto, (fila["tool"], modo)


def test_el_cargador_rapido_lee_igual_toda_la_configuracion():
    archivos = [*(REPO / "config").glob("*.yaml"), *(REPO / "config" / "cli_profiles").glob("*.yaml")]
    assert archivos
    for archivo in archivos:
        texto = archivo.read_text(encoding="utf-8")
        assert safe_load(texto) == yaml.safe_load(texto), archivo.name


def test_el_escritorio_arranca_sin_pausas_y_deja_el_recolector_encendido(tmp_path):
    codigo = f"""
import gc, sys, types
sys.path[:0] = [{str(REPO)!r}, {str(REPO / 'backend')!r}]
import desktop
visto = {{}}
falsa = types.ModuleType("app"); falsa.create_app = lambda: visto.setdefault("durante", gc.isenabled()) or "app"
sys.modules["app"] = falsa
class Servidor:
    def __init__(self, config): pass
    def run(self, sockets=None): visto["sirviendo"] = (gc.isenabled(), gc.get_freeze_count() > 0)
import uvicorn
uvicorn.Config, uvicorn.Server = (lambda *a, **k: visto.setdefault("app", a[0])), Servidor
desktop.run_backend()
print(visto)
"""
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, timeout=60,
                       env={**__import__("os").environ, "ANDROMEDA_DATA_DIR": str(tmp_path)})
    assert "'durante': False" in r.stdout and "'sirviendo': (True, True)" in r.stdout, r.stdout + r.stderr
    assert gc.isenabled()
