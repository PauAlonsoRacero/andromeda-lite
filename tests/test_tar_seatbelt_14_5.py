import io
import tarfile

import pytest

from app.agent import sandbox
from app.media.tts_neural import _safe_extract


def _tar(tmp_path, members):
    p = tmp_path / "a.tar.gz"
    with tarfile.open(p, "w:gz") as t:
        for name, kind, link in members:
            ti = tarfile.TarInfo(name)
            if kind == "file":
                data = b"x"; ti.size = 1; t.addfile(ti, io.BytesIO(data)); continue
            ti.type = tarfile.LNKTYPE if kind == "hard" else tarfile.SYMTYPE
            ti.linkname = link
            t.addfile(ti)
    return p


def test_hardlink_outside_root_rejected(tmp_path):
    p = _tar(tmp_path, [("piper/bin/x", "hard", "../../../../etc/passwd")])
    with pytest.raises(RuntimeError):
        _safe_extract(p, tmp_path / "out")


def test_hardlink_absolute_rejected(tmp_path):
    p = _tar(tmp_path, [("piper/x", "hard", "/etc/passwd")])
    with pytest.raises(RuntimeError):
        _safe_extract(p, tmp_path / "out")


def test_hardlink_inside_root_ok(tmp_path):
    p = _tar(tmp_path, [("piper/a", "file", ""), ("piper/b", "hard", "piper/a")])
    _safe_extract(p, tmp_path / "out")
    assert (tmp_path / "out" / "piper" / "b").exists()


def test_symlink_escape_rejected(tmp_path):
    p = _tar(tmp_path, [("piper/l", "sym", "../../outside")])
    with pytest.raises(RuntimeError):
        _safe_extract(p, tmp_path / "out")


def test_sensitive_home_has_new_entries():
    for s in (".config/gh", ".git-credentials", "Library/Application Support/Google/Chrome", ".zsh_history"):
        assert s in sandbox.SENSITIVE_HOME
