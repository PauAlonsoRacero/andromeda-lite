"""AD4 GP-01: inventario de licencias sin red; falla ante dependencia sin licencia o con licencia no permitida; avisos regenerables."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location("license_inventory", ROOT / "scripts" / "license_inventory.py")
li = importlib.util.module_from_spec(_s)
_s.loader.exec_module(li)


class _D:
    def __init__(self, name, version, lic=None, classifiers=()):
        self.version = version
        self.metadata = _M(name, lic, classifiers)


class _M(dict):
    def __init__(self, name, lic, cl):
        super().__init__(Name=name)
        self._lic, self._cl = lic, list(cl)

    def get(self, k, d=None):
        return {"License-Expression": self._lic, "License": "", "Name": self["Name"]}.get(k, d)

    def get_all(self, k):
        return self._cl if k == "Classifier" else None


def _repo(tmp_path, lock, npm=None, snapshot=""):
    (tmp_path / "backend" / "locks").mkdir(parents=True)
    (tmp_path / "backend" / "locks" / "server-linux.txt").write_text("\n".join(lock), encoding="utf-8")
    (tmp_path / "backend" / "locks" / "dev-linux.txt").write_text("devtool==1.0\n", encoding="utf-8")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package-lock.json").write_text(json.dumps({"packages": {"": {}, **(npm or {})}}), encoding="utf-8")
    if snapshot:
        (tmp_path / "THIRD_PARTY_LICENSES.md").write_text(snapshot, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("expr,verdict", [
    ("MIT", "ok"), ("BSD License", "ok"), ("ISC License (ISCL)", "ok"), ("3-Clause BSD License", "ok"), ("Apache-2.0 OR BSD-3-Clause", "ok"),
    ("(MPL-2.0 OR Apache-2.0)", "ok"), ("Apache Software License; MIT License", "ok"), ("MPL-2.0 AND MIT", "weak"), ("LGPL-3.0-or-later", "weak"),
    ("GPL-3.0-only", "strong"), ("AGPL-3.0", "strong"), ("GNU General Public License v2 (GPLv2)", "strong"), ("MIT AND GPL-2.0", "strong"),
    ("MIT OR GPL-2.0", "ok"), ("SSPL-1.0", "strong"), ("Totally Custom EULA", "unknown"), ("", "unknown"), ("UNKNOWN", "unknown"), ("DESCONOCIDA", "unknown"),
])
def test_politica(expr, verdict):
    assert li.classify(expr)["verdict"] == verdict


def test_falla_ante_paquete_sin_licencia(tmp_path):
    r = _repo(tmp_path, ["alfa==1.0", "beta==2.0"])
    rep = li.build(r, dists=[_D("alfa", "1.0", "MIT")])
    assert [v["name"] for v in rep["violations"]] == ["beta"] and rep["violations"][0]["reason"] == "sin licencia declarada"
    assert li.main(["--check"], r) == 1


def test_falla_ante_licencia_no_permitida_y_pasa_con_excepcion_escrita(tmp_path):
    r = _repo(tmp_path, ["gamma==1.0", "pyinstaller==6.0"])
    rep = li.build(r, dists=[_D("gamma", "1.0", "AGPL-3.0-only"), _D("pyinstaller", "6.0", "GPL-2.0-only")])
    assert [v["name"] for v in rep["violations"]] == ["gamma"] and rep["violations"][0]["reason"].startswith("copyleft fuerte")
    exc = [w for w in rep["warnings"] if w["kind"] == "exception"]
    assert exc and "ADR-017" in exc[0]["why"]


def test_npm_sin_licencia_falla_y_dev_se_ignora(tmp_path):
    r = _repo(tmp_path, ["alfa==1.0"], npm={"node_modules/x": {"version": "1.0.0"}, "node_modules/y": {"version": "1.0.0", "license": "MIT"},
                                             "node_modules/d": {"version": "1.0.0", "dev": True}})
    rep = li.build(r, dists=[_D("alfa", "1.0", "MIT")])
    assert [v["name"] for v in rep["violations"]] == ["x"] and rep["counts"] == {"python": 1, "npm": 2}


def test_instantanea_con_misma_version_manda_sobre_los_metadatos(tmp_path):
    snap = "## Python\n\n| Paquete | Versión | Licencia |\n|---|---|---|\n| alfa | 1.0 | MIT |\n"
    r = _repo(tmp_path, ["alfa==1.0"], snapshot=snap)
    assert li.python_rows(r, dists=[])[0]["license"] == "MIT"                       # no instalado: la instantánea lo resuelve sin red


def test_avisos_se_regeneran_y_detectan_desactualizado(tmp_path):
    r = _repo(tmp_path, ["alfa==1.0"])
    d = [_D("alfa", "1.0", "MIT")]
    assert li.build(r, dists=d)["stale"] is True                                    # aún no existe
    (r / li.NOTICES).write_text(li.build(r, dists=d)["notices"], encoding="utf-8")
    assert li.build(r, dists=d)["stale"] is False and li.build(r, dists=d)["notices"] == li.build(r, dists=d)["notices"]
    (r / li.NOTICES).write_text("a mano", encoding="utf-8")
    assert li.build(r, dists=d)["stale"] is True


def test_revision_antes_de_incorporar_codigo():
    assert li.review_candidate("MIT")["allowed"] is True
    assert li.review_candidate("AGPL-3.0")["mode"] == "external-process-only" and not li.review_candidate("AGPL-3.0")["allowed"]
    assert not li.review_candidate(None)["allowed"] and not li.review_candidate("MPL-2.0", vendored=True)["allowed"]


def test_el_repositorio_real_cumple_la_politica_y_los_avisos_estan_al_dia():
    rep = li.build(ROOT)
    assert rep["violations"] == [] and rep["stale"] is False
    assert (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8").startswith("# Avisos de terceros")
