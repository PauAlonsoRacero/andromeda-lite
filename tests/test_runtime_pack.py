import hashlib
import json
import platform
from pathlib import Path
import sys
import zipfile

import pytest

from app.execution.runtime_pack import directory, install


def test_instala_complemento_verificado_y_es_idempotente(tmp_path):
    root, data = tmp_path / "bundle", tmp_path / "data"
    (root / "packaging").mkdir(parents=True)
    pack = tmp_path / "extras.zip"
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("site-packages/dummy.py", "number = 42")
        archive.writestr("claude/test/manifest.json", "{}")
    manifest = {
        "sha256": hashlib.sha256(pack.read_bytes()).hexdigest(),
        "python": list(sys.version_info[:2]),
        "architecture": platform.machine(),
    }
    (root / "packaging" / "macos-extras.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert directory(root, data) is None
    target = install(root, data, pack)
    assert (target / "site-packages" / "dummy.py").read_text(encoding="utf-8") == "number = 42"
    assert directory(root, data) == target == install(root, data, pack)
    pack.write_bytes(b"distinto")
    with pytest.raises(ValueError, match="SHA-256"):
        install(root, data, pack)
    assert directory(root, data) == target
