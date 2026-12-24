"""CORE-09 (Plan Maestro v10): copias en streaming, cifradas con contraseña, corrupción y ruta maliciosa."""
import json
import os
import zipfile
from pathlib import Path

import pytest

from app.core import backup_crypto as bc

pytestmark = pytest.mark.skipif(not bc.available(), reason="sin la biblioteca cryptography")


def test_cifrar_y_descifrar_ida_y_vuelta(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(os.urandom(3 * 1024 * 1024 + 123))                  # varios trozos + uno parcial
    enc, dec = tmp_path / "a.enc", tmp_path / "a.dec"
    bc.encrypt_file(src, enc, "contraseña-larga")
    assert bc.is_encrypted(enc) and src.read_bytes()[:1000] not in enc.read_bytes()
    bc.decrypt_file(enc, dec, "contraseña-larga")
    assert dec.read_bytes() == src.read_bytes()


def test_contrasena_erronea_falla_sin_dejar_nada(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"x" * 5000)
    enc, dec = tmp_path / "a.enc", tmp_path / "a.dec"
    bc.encrypt_file(src, enc, "contraseña-larga")
    with pytest.raises(bc.WrongPassword):
        bc.decrypt_file(enc, dec, "otra-contraseña")
    assert not dec.exists() and not Path(str(dec) + ".tmp").exists()


@pytest.mark.parametrize("ataque", ["bit", "cortar", "trozo_de_mas", "cabecera"])
def test_alteraciones_detectadas(tmp_path, ataque):
    src = tmp_path / "a.bin"
    src.write_bytes(os.urandom(2 * 1024 * 1024 + 10))
    enc = tmp_path / "a.enc"
    bc.encrypt_file(src, enc, "contraseña-larga", chunk=1024 * 1024)
    b = bytearray(enc.read_bytes())
    if ataque == "bit":
        b[-50] ^= 1
    elif ataque == "cortar":
        b = b[: len(b) - (1024 * 1024 // 2)]
    elif ataque == "trozo_de_mas":
        b += b[-100:]
    elif ataque == "cabecera":
        i = b.index(b'"chunk":') + 8
        b[i] = ord("2") if b[i] != ord("2") else ord("3")
    enc.write_bytes(bytes(b))
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(enc, tmp_path / "x", "contraseña-larga")
    assert not (tmp_path / "x").exists()


def test_contrasena_corta_rechazada(tmp_path):
    (tmp_path / "a").write_bytes(b"1")
    with pytest.raises(bc.BackupCryptoError):
        bc.encrypt_file(tmp_path / "a", tmp_path / "b", "corta")


# ── extremo a extremo por la API ─────────────────────────────────────────────
def _app(tmp_path, monkeypatch, name):
    from test_backup_f76 import _app as _bk
    return _bk(tmp_path, monkeypatch, name)[0]


def test_copia_cifrada_se_restaura_y_contrasena_erronea_no_toca_datos(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        c.app.state.chat_store.upsert_conversation({"id": "c1", "title": "x", "messages": [{"role": "user", "content": "hola"}], "createdAt": 1})
        r = c.post("/api/backup/export", json={"password": "secreto-de-prueba"}).json()
        assert r["encrypted"] and r["name"].endswith(".zip.enc")
        enc = Path(r["path"])
        assert bc.is_encrypted(enc) and b"hola" not in enc.read_bytes()
        assert not list(enc.parent.glob(".*.tmp"))                       # el .zip en claro no se quedó
    data = enc.read_bytes()
    with _app(tmp_path, monkeypatch, "b") as c2:
        rep = c2.post("/api/backup/inspect", files={"file": ("x.zip.enc", data, "application/octet-stream")}).json()
        assert rep.get("needs_password") and rep["name"].endswith(".zip.enc")
        mala = c2.post("/api/backup/restore", json={"name": rep["name"], "password": "incorrecta-123"})
        assert mala.status_code == 422 and c2.app.state.chat_store.count() == 0
        assert not list(Path(rep["path"] if "path" in rep else c2.app.state.settings.memory_db_path).parent.rglob("*.dec"))
        ok = c2.post("/api/backup/inspect", json={"name": rep["name"], "password": "secreto-de-prueba"}).json()
        assert ok["ok"] and ok["encrypted"] and ok["conversations"]["nuevas"] == 1
        res = c2.post("/api/backup/restore", json={"name": rep["name"], "password": "secreto-de-prueba"}).json()
        assert res["ok"] and c2.app.state.chat_store.count() == 1


def test_copia_grande_en_streaming(tmp_path, monkeypatch):
    """Un proyecto de 40 MB se copia por trozos: la copia se crea y se verifica; el miembro conserva su hash."""
    with _app(tmp_path, monkeypatch, "a") as c:
        base = Path(c.app.state.settings.memory_db_path).parent
        (base / "projects" / "p1").mkdir(parents=True)
        grande = base / "projects" / "p1" / "datos.bin"
        with open(grande, "wb") as fh:
            for _ in range(40):
                fh.write(os.urandom(1024 * 1024))
        r = c.post("/api/backup/export").json()
        from app.core import backup as bk
        man = bk.verify(Path(r["path"]))
        import hashlib
        assert man["files"]["projects/p1/datos.bin"]["sha256"] == hashlib.sha256(grande.read_bytes()).hexdigest()


def test_corrupcion_y_ruta_maliciosa(tmp_path, monkeypatch):
    from app.core import backup as bk
    with _app(tmp_path, monkeypatch, "a") as c:
        ruta = Path(c.post("/api/backup/export").json()["path"])
    # corrupción: un miembro cambiado
    mal = tmp_path / "andromeda-mal.zip"
    with zipfile.ZipFile(ruta) as z, zipfile.ZipFile(mal, "w") as w:
        for i in z.infolist():
            d = z.read(i.filename)
            w.writestr(i, b"[]" if i.filename == "conversations.json" and d != b"[]" else (d + b" " if i.filename == "memories.json" else d))
    with pytest.raises(bk.BackupError):
        bk.verify(mal)
    # ruta maliciosa
    evil = tmp_path / "andromeda-evil.zip"
    with zipfile.ZipFile(ruta) as z, zipfile.ZipFile(evil, "w") as w:
        man = json.loads(z.read("manifest.json"))
        man["files"]["../../etc/x"] = {"sha256": "0", "size": 1}
        w.writestr("manifest.json", json.dumps(man))
        w.writestr("../../etc/x", b"1")
    with pytest.raises(bk.BackupError):
        bk.verify(evil)


def test_restauracion_parcial_sin_perfil_ni_ajustes(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        base = Path(c.app.state.settings.memory_db_path).parent
        (base / "ui_state.json").write_text(json.dumps({"andromeda_theme": "light"}))
        c.app.state.memory_profile.upsert_fact("nombre", "Pau")
        data = Path(c.post("/api/backup/export").json()["path"]).read_bytes()
    with _app(tmp_path, monkeypatch, "b") as c2:
        base2 = Path(c2.app.state.settings.memory_db_path).parent
        (base2 / "ui_state.json").write_text(json.dumps({"andromeda_theme": "dark"}))
        n = c2.post("/api/backup/inspect", files={"file": ("x.zip", data, "application/zip")}).json()["name"]
        res = c2.post("/api/backup/restore", json={"name": n}).json()
        assert res["ok"] and res["settings"] is False
        assert json.loads((base2 / "ui_state.json").read_text())["andromeda_theme"] == "dark"   # lo tuyo no se pisa
