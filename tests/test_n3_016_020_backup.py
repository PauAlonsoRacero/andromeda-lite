"""N3-016..N3-020 — backup cifrado sin zip en claro, temporales únicos, restore con prevalidación, KDF y cuotas."""
import asyncio
import hashlib
import json
import struct
import zipfile
from pathlib import Path

import pytest

from app.core import backup as bk
from app.core import backup_crypto as bc

pytestmark = pytest.mark.skipif(not bc.available(), reason="sin la biblioteca cryptography")
PW = "contraseña-larga"


def _app(tmp_path, monkeypatch, name):
    from test_backup_f76 import _app as _bk
    return _bk(tmp_path, monkeypatch, name)[0]


def _run(c, coro):
    return asyncio.run(coro)


# ── N3-016 ─────────────────────────────────────────────────────────────────────
def test_n3_016_cifrada_nunca_deja_zip_en_claro_ni_en_fase_intermedia(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        c.app.state.chat_store.upsert_conversation({"id": "c1", "title": "x", "messages": [{"role": "user", "content": "SECRETO-CANARIO"}], "createdAt": 1})
        dest = tmp_path / "out"
        dest.mkdir()
        visto = []
        orig = bk._write_member

        def espia(z, name, src):
            r = orig(z, name, src)
            for f in dest.iterdir():
                visto.append((f.name, f.read_bytes()[:4]))
            return r
        monkeypatch.setattr(bk, "_write_member", espia)
        r = _run(c, bk.build(c.app, dest, password=PW))
        assert visto and all(cabecera != b"PK\x03\x04" for _, cabecera in visto)
        assert sorted(p.name for p in dest.iterdir()) == [r["name"]]
        assert b"SECRETO-CANARIO" not in Path(r["path"]).read_bytes()
        # ida y vuelta: el zip descifrado es válido y verifica
        with bk.plain_copy(Path(r["path"]), PW) as plano:
            assert bk.verify(plano)["encrypted"] is True


def test_n3_016_fallo_a_mitad_no_deja_temporales(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        dest = tmp_path / "out"
        dest.mkdir()
        monkeypatch.setattr(bk, "_write_member", lambda *a: (_ for _ in ()).throw(OSError("disco lleno")))
        with pytest.raises(OSError):
            _run(c, bk.build(c.app, dest, password=PW))
        assert list(dest.iterdir()) == []


# ── N3-017 ─────────────────────────────────────────────────────────────────────
def test_n3_017_dos_builds_el_mismo_segundo_no_se_pisan(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        monkeypatch.setattr(bk.time, "strftime", lambda f, *a: "20260101-000000" if "%H" in f else "2026-01-01T00:00:00Z")
        dest = tmp_path / "out"
        r1 = _run(c, bk.build(c.app, dest))
        r2 = _run(c, bk.build(c.app, dest))
        r3 = _run(c, bk.build(c.app, dest, password=PW))
        assert len({r1["name"], r2["name"], r3["name"]}) == 3
        bk.verify(Path(r1["path"]))
        bk.verify(Path(r2["path"]))
        assert not list(dest.glob(".*"))


def test_n3_017_inspect_concurrentes_usan_temporales_distintos(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        r = _run(c, bk.build(c.app, tmp_path / "o", password=PW))
        with bk.plain_copy(Path(r["path"]), PW) as a, bk.plain_copy(Path(r["path"]), PW) as b:
            assert a != b and a.exists() and b.exists()
            bk.verify(a)
        assert not a.exists() and not b.exists()
        assert not list((tmp_path / "o").glob(".*"))


# ── N3-018 ─────────────────────────────────────────────────────────────────────
def _reescribe(src: Path, dst: Path, memorias=None, convs=None):
    with zipfile.ZipFile(src) as z:
        datos = {i.filename: z.read(i.filename) for i in z.infolist()}
    man = json.loads(datos["manifest.json"])
    for nombre, valor in (("memories.json", memorias), ("conversations.json", convs)):
        if valor is not None:
            b = json.dumps(valor).encode()
            datos[nombre] = b
            man["files"][nombre] = {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}
    datos["manifest.json"] = json.dumps(man).encode()
    with zipfile.ZipFile(dst, "w") as w:
        for n, b in datos.items():
            w.writestr(n, b)


def test_n3_018_payload_invalido_no_cambia_nada(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        base = Path(c.app.state.settings.memory_db_path).parent
        (base / "projects" / "p").mkdir(parents=True)
        (base / "projects" / "p" / "f.txt").write_text("hola")
        r = _run(c, bk.build(c.app))
    with _app(tmp_path, monkeypatch, "b") as c2:
        mala = tmp_path / "andromeda-mala.zip"
        _reescribe(Path(r["path"]), mala,
                   memorias=[{"content": "Vivo en Badalona", "importance": "abc"}],
                   convs=[{"id": "c9", "title": "t", "messages": [], "createdAt": 1}])
        with pytest.raises(bk.BackupError):
            _run(c2, bk._restore_plain(c2.app, mala))
        assert c2.app.state.chat_store.count() == 0
        assert not (Path(c2.app.state.settings.memory_db_path).parent / "projects").exists()
        assert not list(Path(c2.app.state.settings.memory_db_path).parent.rglob("andromeda-pre-restauracion*"))


def test_n3_018_fallo_de_disco_es_parcial_honesto_y_reintento_no_duplica(tmp_path, monkeypatch):
    with _app(tmp_path, monkeypatch, "a") as c:
        base = Path(c.app.state.settings.memory_db_path).parent
        c.app.state.chat_store.upsert_conversation({"id": "c1", "title": "x", "messages": [{"role": "user", "content": "hola"}], "createdAt": 1})
        for n in ("a", "b"):
            (base / "projects" / n).mkdir(parents=True)
            (base / "projects" / n / "f.txt").write_text(n)
        r = _run(c, bk.build(c.app))
    with _app(tmp_path, monkeypatch, "b") as c2:
        orig, llamadas = bk._copy_atomic, []

        def falla_segunda(z, n, destino):
            llamadas.append(n)
            if len(llamadas) == 2:
                raise OSError("disco lleno")
            return orig(z, n, destino)
        monkeypatch.setattr(bk, "_copy_atomic", falla_segunda)
        with pytest.raises(bk.BackupError, match="interrumpió a medias"):
            _run(c2, bk._restore_plain(c2.app, Path(r["path"])))
        base2 = Path(c2.app.state.settings.memory_db_path).parent
        assert len(list((base2 / "projects").rglob("*.txt"))) == 1 and not list(base2.rglob("*.part"))
        monkeypatch.setattr(bk, "_copy_atomic", orig)
        res = _run(c2, bk._restore_plain(c2.app, Path(r["path"])))
        assert res["files"] == 1 and res["files_skipped"] == 1 and res["conversations"] == 0
        assert c2.app.state.chat_store.count() == 1


# ── N3-019 / N3-020 ────────────────────────────────────────────────────────────
def _enc_con_cabecera(tmp_path, **cambios) -> Path:
    h = {"v": 1, "kdf": "scrypt", "n": 2 ** 15, "r": 8, "p": 1, "salt": "AAAAAAAAAAAAAAAAAAAAAA==", "aead": "AES-256-GCM-STREAM",
         "chunk": 1 << 20, "nonce_prefix": "AAAAAAAAAAA="}
    h.update(cambios)
    raw = json.dumps(h).encode()
    f = tmp_path / "x.enc"
    f.write_bytes(bc.MAGIC + struct.pack(">I", len(raw)) + raw)
    return f


@pytest.mark.parametrize("cambios", [
    {"n": 2 ** 20, "r": 32, "p": 16}, {"n": 2 ** 15 + 1}, {"n": 0}, {"n": -4}, {"r": 0}, {"p": 0}, {"r": 33},
    {"n": "32768"}, {"n": True}, {"n": 2 ** 30}, {"n": 2 ** 18, "r": 16},
])
def test_n3_019_kdf_fuera_de_presupuesto_no_deriva_la_clave(tmp_path, monkeypatch, cambios):
    llamadas = []
    monkeypatch.setattr(bc, "_key", lambda *a, **k: llamadas.append(1) or b"0" * 32)
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(_enc_con_cabecera(tmp_path, **cambios), tmp_path / "o", PW)
    assert not llamadas and not (tmp_path / "o").exists()


def test_n3_019_formato_actual_sigue_siendo_compatible(tmp_path):
    (tmp_path / "a").write_bytes(b"datos" * 1000)
    bc.encrypt_file(tmp_path / "a", tmp_path / "a.enc", PW)
    bc.decrypt_file(tmp_path / "a.enc", tmp_path / "a.dec", PW)
    assert (tmp_path / "a.dec").read_bytes() == b"datos" * 1000


@pytest.mark.parametrize("cambios", [
    {"chunk": 2 ** 40}, {"chunk": -1}, {"chunk": 0}, {"chunk": "1"}, {"chunk": 1.5}, {"chunk": None},
    {"salt": "no-es-base64!!"}, {"salt": "AAAA"}, {"nonce_prefix": 5}, {"nonce_prefix": "AAAA"},
])
def test_n3_020_cabecera_invalida_es_error_de_dominio(tmp_path, cambios):
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(_enc_con_cabecera(tmp_path, **cambios), tmp_path / "o", PW)
    assert not (tmp_path / "o").exists() and not list(tmp_path.glob(".o*"))


@pytest.mark.parametrize("corte", [3, 17, 19, 25])
def test_n3_020_truncados_son_error_de_dominio(tmp_path, corte):
    (tmp_path / "a").write_bytes(b"x" * 100)
    bc.encrypt_file(tmp_path / "a", tmp_path / "a.enc", PW)
    b = (tmp_path / "a.enc").read_bytes()
    (tmp_path / "t.enc").write_bytes(b[:corte])
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(tmp_path / "t.enc", tmp_path / "o", PW)


def test_n3_020_trozo_enorme_o_cabecera_no_objeto_sin_lectura_grande(tmp_path):
    f = _enc_con_cabecera(tmp_path)
    f.write_bytes(f.read_bytes() + struct.pack(">I", 0xFFFFFFFF) + b"zz")
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(f, tmp_path / "o", PW)
    raw = b"[1,2]"
    (tmp_path / "l.enc").write_bytes(bc.MAGIC + struct.pack(">I", len(raw)) + raw)
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(tmp_path / "l.enc", tmp_path / "o", PW)
    assert not (tmp_path / "o").exists()


def test_n3_020_cuotas_de_total_y_contador(tmp_path, monkeypatch):
    (tmp_path / "a").write_bytes(b"x" * 20000)
    bc.encrypt_file(tmp_path / "a", tmp_path / "a.enc", PW, chunk=bc.MIN_CHUNK)
    monkeypatch.setattr(bc, "MAX_CHUNKS", 2)
    with pytest.raises(bc.BackupCryptoError, match="límites"):
        bc.decrypt_file(tmp_path / "a.enc", tmp_path / "o", PW)
    monkeypatch.setattr(bc, "MAX_CHUNKS", 1000)
    monkeypatch.setattr(bc, "MAX_TOTAL_CT", 5000)
    with pytest.raises(bc.BackupCryptoError, match="límites"):
        bc.decrypt_file(tmp_path / "a.enc", tmp_path / "o", PW)
    assert not (tmp_path / "o").exists()
