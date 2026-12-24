import os
import time

import pytest

from app.mcp import spill


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_SPILL_RAW", raising=False)
    return tmp_path


SECRET = "sk-" + "a1b2c3d4e5f6g7h8i9j0"


def _big(extra=""):
    return ("línea normal de datos\n" * 600) + extra


def test_secrets_redacted_by_default(ws):
    out, rel = spill.maybe_spill(_big(f"api_key = {SECRET}\ncorreo pau@example.com\n"), "bash", 100)
    body = (ws / rel).read_text()
    assert SECRET not in body and "[oculto:" in body
    assert "pau@example.com" in body            # correos y datos útiles se conservan
    assert "ocultado" in out


def test_raw_opt_in_keeps_original(ws, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SPILL_RAW", "1")
    _, rel = spill.maybe_spill(_big(f"token: {SECRET}\n"), "bash", 100)
    assert SECRET in (ws / rel).read_text()


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_permissions_private(ws):
    _, rel = spill.maybe_spill(_big(), "t", 100)
    assert (ws / rel).stat().st_mode & 0o777 == 0o600
    assert (ws / ".andromeda" / "tool-output").stat().st_mode & 0o777 == 0o700


def test_purge_by_age_and_size(ws):
    d = spill.spill_dir(); d.mkdir(parents=True)
    old = d / "old.txt"; old.write_text("x"); t = time.time() - 9 * 86400; os.utime(old, (t, t))
    new = d / "new.txt"; new.write_text("y" * 10)
    assert spill.purge(d) == 1 and not old.exists() and new.exists()
    a = d / "a.txt"; a.write_text("z" * 100); os.utime(a, (time.time() - 50,) * 2)
    assert spill.purge(d, max_bytes=50) >= 1 and not a.exists()


def test_short_text_untouched(ws):
    assert spill.maybe_spill("corto", "t", 100) == ("corto", None)
