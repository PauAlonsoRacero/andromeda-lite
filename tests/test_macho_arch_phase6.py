import struct
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_macho_arch as m  # noqa: E402


def thin(cpu):
    return struct.pack("<IIIIIII", 0xFEEDFACF, cpu, 0, 2, 0, 0, 0) + b"\0" * 64


def fat(*cpus):
    b = struct.pack(">II", 0xCAFEBABE, len(cpus))
    for c in cpus:
        b += struct.pack(">IIIII", c, 0, 4096, 100, 14)
    return b + b"\0" * 64


def w(tmp_path, data):
    p = tmp_path / "bin"
    p.write_bytes(data)
    return p


def test_arm64_thin(tmp_path):
    assert m.archs(w(tmp_path, thin(0x0100000C))) == ["arm64"]


def test_x86_64_thin(tmp_path):
    assert m.archs(w(tmp_path, thin(0x01000007))) == ["x86_64"]


def test_universal(tmp_path):
    assert m.archs(w(tmp_path, fat(0x01000007, 0x0100000C))) == ["x86_64", "arm64"]


def test_not_macho_and_short(tmp_path):
    with pytest.raises(ValueError):
        m.archs(w(tmp_path, b"MZ" + b"\0" * 100))
    with pytest.raises(ValueError):
        m.archs(w(tmp_path, b"abc"))


def test_cli_require_arm64(tmp_path):
    ok, bad = w(tmp_path, thin(0x0100000C)), tmp_path / "x"
    bad.write_bytes(thin(0x01000007))
    run = lambda p: subprocess.run([sys.executable, m.__file__, str(p), "--require", "arm64"], capture_output=True).returncode  # noqa: E731
    assert run(ok) == 0 and run(bad) == 1


def test_fake_fat_count_rejected(tmp_path):
    with pytest.raises(ValueError):
        m.archs(w(tmp_path, struct.pack(">II", 0xCAFEBABE, 9999) + b"\0" * 64))
