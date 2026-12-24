"""PERF-ARCH (calidad, 1 dic): un `except Exception` que devuelve el valor vacío ocultaba la corrupción de los JSON de MLOps y el
siguiente guardado sobrescribía el archivo dañado (pérdida silenciosa). Ahora el dañado se aparta como `.corrupt-<epoch>`."""
import json

import pytest

from app.core.fsutil import read_json_or


def test_read_json_or_falta_y_correcto(tmp_path):
    assert read_json_or(tmp_path / "no.json", {"x": 1}) == {"x": 1}
    (tmp_path / "ok.json").write_text('{"a": 2}', encoding="utf-8")
    assert read_json_or(tmp_path / "ok.json", None) == {"a": 2}


def test_read_json_or_aparta_el_corrupto(tmp_path):
    p = tmp_path / "datos.json"
    p.write_text('{"a": 2', encoding="utf-8")
    assert read_json_or(p, {}) == {}
    apartados = list(tmp_path.glob("datos.json.corrupt-*"))
    assert len(apartados) == 1 and apartados[0].read_text(encoding="utf-8") == '{"a": 2'
    assert not p.exists()


@pytest.mark.parametrize("modulo,clase,accion", [
    ("app.mlops.feedback", "FeedbackStore", lambda s: s.record("r1", True, model="m")),
    ("app.mlops.registry", "ModelRegistry", lambda s: s.register("m", "v1")),
])
def test_almacen_mlops_no_sobrescribe_un_archivo_danado(tmp_path, modulo, clase, accion):
    import importlib
    p = tmp_path / "estado.json"
    p.write_text('{"roto": tru', encoding="utf-8")
    store = getattr(importlib.import_module(modulo), clase)(p)
    accion(store)
    assert store._read() and store.path.with_suffix(".db").exists()               # ENV-MLOPS-01: el estado nuevo vive en SQLite
    assert [x.read_text(encoding="utf-8") for x in tmp_path.glob("estado.json.corrupt-*")] == ['{"roto": tru']
