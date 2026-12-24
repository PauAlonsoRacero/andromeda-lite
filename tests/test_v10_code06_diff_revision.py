"""CODE-06: diff por turno y revisión por archivo (aceptar / rechazar). Rechazar restaura EXACTAMENTE (hash idéntico); sin pérdida de cambios."""
import hashlib

import pytest
from fastapi.testclient import TestClient

from app.core.version_store import VersionError, VersionStore


@pytest.fixture
def st(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    s = VersionStore(root, tmp_path / "store")
    yield s
    s.close()


def sha(st, rel):
    p = st.root / rel
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def test_rechazar_un_archivo_restaura_el_hash_exacto_aunque_se_editara_dos_veces(st):
    (st.root / "a.py").write_bytes(b"print(1)\r\n\x00bin\xff")
    (st.root / "b.py").write_text("otro")
    h0 = sha(st, "a.py")
    cp = st.begin("c", "t1")
    st.write(cp, "a.py", b"print(2)\n")
    st.write(cp, "a.py", b"print(3)\n")                       # dos escrituras del mismo archivo en el turno
    st.write(cp, "b.py", b"cambiado")
    r = st.restore_files(cp, ["a.py"])
    assert r["conflicts"] == [] and r["restored"] == ["a.py"]
    assert sha(st, "a.py") == h0                                # hash idéntico al original
    assert (st.root / "b.py").read_text() == "cambiado"         # lo demás no se toca


def test_rechazar_un_archivo_creado_lo_borra(st):
    cp = st.begin("c", "t1")
    st.write(cp, "nuevo.txt", b"x")
    st.restore_files(cp, ["nuevo.txt"])
    assert not (st.root / "nuevo.txt").exists()


def test_conflicto_si_el_usuario_edito_despues_y_no_se_pierde_nada(st):
    (st.root / "a.txt").write_text("uno")
    cp = st.begin("c", "t1")
    st.write(cp, "a.txt", b"agente")
    (st.root / "a.txt").write_text("mio editado a mano")
    r = st.restore_files(cp, ["a.txt"])
    assert r["conflicts"] == ["a.txt"] and r["restored"] == [] and (st.root / "a.txt").read_text() == "mio editado a mano"
    r2 = st.restore_files(cp, ["a.txt"], force=True)             # rechazar de todos modos…
    assert r2["restored"] == ["a.txt"] and (st.root / "a.txt").read_text() == "uno"
    # …pero la versión del usuario quedó guardada y se puede recuperar deshaciendo el deshacer
    st.restore(r2["undo_cp"])
    assert (st.root / "a.txt").read_text() == "mio editado a mano"


def test_edicion_multiple_no_es_falso_conflicto_al_restaurar_el_turno(st):
    (st.root / "a.txt").write_text("v0")
    cp = st.begin("c", "t1")
    st.write(cp, "a.txt", b"v1")
    st.write(cp, "a.txt", b"v2")
    r = st.restore(cp)
    assert r["conflicts"] == [] and (st.root / "a.txt").read_text() == "v0"


def test_restore_files_ruta_ajena_al_punto(st):
    cp = st.begin("c", "t1")
    st.write(cp, "a.txt", b"x")
    with pytest.raises(VersionError):
        st.restore_files(cp, ["otro.txt"])


def test_estado_de_revision_persiste(st):
    cp = st.begin("c", "t1")
    st.write(cp, "a.txt", b"x")
    st.write(cp, "b.txt", b"y")
    assert st.reviews(cp) == {}
    st.set_review(cp, "a.txt", "accepted")
    st.set_review(cp, "b.txt", "rejected")
    assert st.reviews(cp) == {"a.txt": "accepted", "b.txt": "rejected"}
    st.set_review(cp, "a.txt", "rejected")                       # se puede cambiar
    assert st.reviews(cp)["a.txt"] == "rejected"
    with pytest.raises(VersionError):
        st.set_review(cp, "a.txt", "quizas")


def test_mover_se_rechaza_devolviendo_el_archivo(st):
    (st.root / "a.txt").write_text("hola")
    cp = st.begin("c", "t1")
    st.move(cp, "a.txt", "b.txt")
    st.restore_files(cp, ["b.txt"])
    assert (st.root / "a.txt").read_text() == "hola" and not (st.root / "b.txt").exists()


# ── HTTP ────────────────────────────────────────────────────────────────────
def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    return create_app()


def test_http_cambios_con_estado_y_revision_por_archivo(tmp_path, monkeypatch):
    proj = tmp_path / "proy"
    proj.mkdir()
    (proj / "a.txt").write_text("uno")
    app = _app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        fid = c.post("/api/code/folders", headers=h, json={"path": str(proj)}).json()
        fid = fid.get("id") or fid["folder"]["id"]
        from app.routes.code import _store
        st = _store(fid)
        cp = st.begin("c1", "job", "agente")
        st.write(cp, "a.txt", b"dos\n")
        st.write(cp, "n.txt", b"nuevo\n")
        d = c.get(f"/api/code/folders/{fid}/changes/{cp}", headers=h).json()
        assert {f["path"] for f in d["files"]} == {"a.txt", "n.txt"}
        assert all(f["review"] == "pending" and f["conflict"] is False for f in d["files"])
        assert d["summary"] == {"files": 2, "accepted": 0, "rejected": 0, "pending": 2, "partial": 0, "mixed": 0} and d["hunks"] is True
        base = f"/api/code/folders/{fid}/changes/{cp}/review"
        assert c.post(base, headers=h, json={"path": "a.txt", "action": "accept"}).json()["review"] == "accepted"
        r = c.post(base, headers=h, json={"path": "n.txt", "action": "reject"})
        assert r.status_code == 200 and not (proj / "n.txt").exists()
        d = c.get(f"/api/code/folders/{fid}/changes/{cp}", headers=h).json()
        assert d["summary"] == {"files": 2, "accepted": 1, "rejected": 1, "pending": 0, "partial": 0, "mixed": 0}
        # conflicto: el usuario edita a mano y luego rechaza
        (proj / "a.txt").write_text("a mano")
        c.post(base, headers=h, json={"path": "a.txt", "action": "accept"})          # estado previo irrelevante
        r = c.post(base, headers=h, json={"path": "a.txt", "action": "reject"})
        assert r.status_code == 409 and r.json()["conflicts"] == ["a.txt"] and (proj / "a.txt").read_text() == "a mano"
        r = c.post(base, headers=h, json={"path": "a.txt", "action": "reject", "force": True})
        assert r.status_code == 200 and (proj / "a.txt").read_text() == "uno"
        assert c.post(base, headers=h, json={"path": "a.txt", "action": "bypass"}).status_code == 400
        assert c.post(base, headers=h, json={"path": "../x", "action": "accept"}).status_code == 400
