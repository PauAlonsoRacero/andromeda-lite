"""SPIKE 7.2 — MODELO de actualizador verificado (solo en pruebas; Andromeda NO contiene código que se actualice solo).

Esto comprueba la POLÍTICA que debe cumplir cualquier actualizador que se elija (Velopack, tufup u otro): firma válida, hash del paquete,
sin retroceso de versión (anti-rollback del atacante), instalación atómica y vuelta atrás si la nueva versión no arranca.
NO prueba Velopack ni tufup: ninguno se ha instalado ni ejecutado aquí.
"""
import hashlib
import json
import shutil

import pytest

crypto = pytest.importorskip("cryptography")
from cryptography.exceptions import InvalidSignature  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402


def parse(v):
    return tuple(int(x) for x in v.split("."))


class Updater:
    def __init__(self, root, pubkey, current):
        self.root, self.pub, self.current = root, pubkey, current

    def verify_manifest(self, manifest: bytes, sig: bytes) -> dict:
        try:
            self.pub.verify(sig, manifest)
        except InvalidSignature as exc:
            raise ValueError("firma no válida") from exc
        m = json.loads(manifest)
        if parse(m["version"]) <= parse(self.current):
            raise ValueError("versión no superior (posible ataque de retroceso)")
        return m

    def install(self, manifest: bytes, sig: bytes, payload: bytes, healthy) -> str:
        m = self.verify_manifest(manifest, sig)
        if hashlib.sha256(payload).hexdigest() != m["sha256"]:
            raise ValueError("el hash del paquete no coincide")
        cur, new, old = self.root / "current", self.root / "new", self.root / "previous"
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        (new / "app.bin").write_bytes(payload)
        (new / "VERSION").write_text(m["version"])
        shutil.rmtree(old, ignore_errors=True)
        cur.rename(old)                                   # la anterior se conserva intacta
        new.rename(cur)
        if not healthy(cur):                              # la nueva no arranca → vuelta atrás
            shutil.rmtree(cur)
            old.rename(cur)
            return "rolled_back"
        return "updated"


@pytest.fixture
def env(tmp_path):
    key = Ed25519PrivateKey.generate()
    (tmp_path / "current").mkdir()
    (tmp_path / "current" / "VERSION").write_text("1.0.0")
    (tmp_path / "current" / "app.bin").write_bytes(b"v1")
    payload = b"v2-binary"
    man = json.dumps({"version": "1.1.0", "sha256": hashlib.sha256(payload).hexdigest()}).encode()
    return tmp_path, key, Updater(tmp_path, key.public_key(), "1.0.0"), man, key.sign(man), payload


def test_valid_update_installs(env):
    root, _, up, man, sig, payload = env
    assert up.install(man, sig, payload, lambda p: True) == "updated"
    assert (root / "current" / "VERSION").read_text() == "1.1.0" and (root / "previous" / "VERSION").read_text() == "1.0.0"


def test_invalid_signature_rejected_and_nothing_changes(env):
    root, _, up, man, sig, payload = env
    other = Ed25519PrivateKey.generate().sign(man)
    with pytest.raises(ValueError, match="firma"):
        up.install(man, other, payload, lambda p: True)
    assert (root / "current" / "VERSION").read_text() == "1.0.0"


def test_tampered_manifest_rejected(env):
    _, _, up, man, sig, payload = env
    with pytest.raises(ValueError, match="firma"):
        up.install(man.replace(b"1.1.0", b"9.9.9"), sig, payload, lambda p: True)


def test_tampered_payload_rejected(env):
    root, _, up, man, sig, _ = env
    with pytest.raises(ValueError, match="hash"):
        up.install(man, sig, b"malicioso", lambda p: True)
    assert (root / "current" / "app.bin").read_bytes() == b"v1"


def test_downgrade_attack_rejected(env):
    _, key, up, _, _, payload = env
    old = json.dumps({"version": "0.9.0", "sha256": hashlib.sha256(payload).hexdigest()}).encode()
    with pytest.raises(ValueError, match="retroceso"):
        up.install(old, key.sign(old), payload, lambda p: True)


def test_same_version_rejected(env):
    _, key, up, _, _, payload = env
    same = json.dumps({"version": "1.0.0", "sha256": hashlib.sha256(payload).hexdigest()}).encode()
    with pytest.raises(ValueError):
        up.install(same, key.sign(same), payload, lambda p: True)


def test_rollback_when_new_version_is_unhealthy(env):
    root, _, up, man, sig, payload = env
    assert up.install(man, sig, payload, lambda p: False) == "rolled_back"
    assert (root / "current" / "VERSION").read_text() == "1.0.0" and (root / "current" / "app.bin").read_bytes() == b"v1"
    assert not (root / "previous").exists()


def test_interrupted_before_swap_keeps_current(env, monkeypatch):
    root, _, up, man, sig, payload = env
    real = shutil.rmtree

    def boom(p, *a, **k):
        if str(p).endswith("previous"):
            raise OSError("disco lleno")
        return real(p, *a, **k)
    monkeypatch.setattr(shutil, "rmtree", boom)
    with pytest.raises(OSError):
        up.install(man, sig, payload, lambda p: True)
    assert (root / "current" / "VERSION").read_text() == "1.0.0"          # la versión en uso no se tocó
