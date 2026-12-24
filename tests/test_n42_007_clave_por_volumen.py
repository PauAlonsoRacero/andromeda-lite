"""N42-007 — la clave de ruta depende del volumen: en uno sensible a mayúsculas, «A.txt» y «a.txt» son archivos distintos."""
import unicodedata

import pytest

from app.core import version_store as vs
from app.core.version_store import VersionStore, path_key


def _store(tmp_path, monkeypatch=None, sondeo=None):
    root = tmp_path / "ws"; root.mkdir(exist_ok=True)
    if monkeypatch and sondeo is not None:
        monkeypatch.setattr(vs, "_probe_volume", lambda r: sondeo)
    return VersionStore(root, tmp_path / "store")


def test_volumen_sensible_no_fusiona_mayusculas(tmp_path, monkeypatch):
    st = _store(tmp_path, monkeypatch, (False, False))
    cp = st.begin("c", "t")
    st.write(cp, "A.txt", b"1")
    st.write(cp, "a.txt", b"2")
    assert st.key("A.txt") != st.key("a.txt")
    assert [h["after"] for h in st.history("A.txt")] != [h["after"] for h in st.history("a.txt")]
    assert len(st.history("A.txt")) == 1 and len(st.history("a.txt")) == 1


def test_volumen_insensible_si_fusiona(tmp_path, monkeypatch):
    st = _store(tmp_path, monkeypatch, (True, True))
    assert st.key("A.txt") == st.key("a.TXT")
    assert st.key(unicodedata.normalize("NFD", "é")) == st.key(unicodedata.normalize("NFC", "É"))


def test_normalizacion_distinta_en_volumen_exacto(tmp_path, monkeypatch):
    st = _store(tmp_path, monkeypatch, (False, False))
    assert st.key(unicodedata.normalize("NFD", "é.txt")) != st.key(unicodedata.normalize("NFC", "é.txt"))


def test_sondeo_real_no_deja_residuos_y_devuelve_booleanos(tmp_path):
    r = tmp_path / "w"; r.mkdir()
    res = vs._probe_volume(r)
    assert isinstance(res, tuple) and len(res) == 2 and all(isinstance(x, bool) for x in res)
    assert list(r.iterdir()) == []


def test_sondeo_imposible_cae_al_comportamiento_anterior(tmp_path):
    assert vs._probe_volume(tmp_path / "no-existe") == (True, True)


def test_migracion_no_fusiona_filas_existentes(tmp_path, monkeypatch):
    st = _store(tmp_path, monkeypatch, (True, True))               # almacén creado como insensible: ambas rutas comparten pkey
    cp = st.begin("c", "t")
    st.write(cp, "A.txt", b"1")
    st.write(cp, "a.txt", b"2")
    assert len({r[0] for r in st.db.execute("SELECT pkey FROM changes")}) == 1
    st.db.close()
    monkeypatch.setattr(vs, "_probe_volume", lambda r: (False, False))
    st2 = VersionStore(tmp_path / "ws", tmp_path / "store")        # el volumen ahora es sensible → se recalcula pkey sin fusionar
    assert len({r[0] for r in st2.db.execute("SELECT pkey FROM changes")}) == 2
    assert len(st2.history("A.txt")) == 1 and len(st2.history("a.txt")) == 1


def test_path_key_global_conserva_su_comportamiento():
    assert path_key("A\\b") == "a/b"
