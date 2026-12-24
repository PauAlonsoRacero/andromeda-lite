"""F86 — manifiestos winget/Scoop/Homebrew: versión y hashes salen de la release real; nada inventado."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("gen_channels", ROOT / "scripts" / "gen_channel_manifests.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
V = (ROOT / "VERSION").read_text().strip()
H1, H2 = "a" * 64, "b" * 64
SUMS = f"{H1}  Andromeda-Setup-{V}.exe\n{H2}  Andromeda-macos.zip\n{'c' * 64}  SBOM.json\n"


def test_render_completo():
    r = g.render(V, g.parse_sums(SUMS))
    assert set(r) == {"andromeda.json", "andromeda.rb", "Pablo.Andromeda.yaml"}
    sc = json.loads(r["andromeda.json"])
    assert sc["version"] == V and sc["architecture"]["64bit"]["hash"] == H1.upper() and f"v{V}" in sc["architecture"]["64bit"]["url"]
    assert f'sha256 "{H2}"' in r["andromeda.rb"] and f'version "{V}"' in r["andromeda.rb"]
    assert f"InstallerSha256: {H1.upper()}" in r["Pablo.Andromeda.yaml"] and f"PackageVersion: {V}" in r["Pablo.Andromeda.yaml"]
    assert all("{{" not in v for v in r.values())


def test_sin_hash_no_genera_nada():
    with pytest.raises(SystemExit):
        g.render(V, g.parse_sums(f"{H1}  Andromeda-Setup-{V}.exe\n"))


def test_parse_sums_formatos():
    assert g.parse_sums(f"{H1} *dir/x.exe\nbasura\n") == {"x.exe": H1}


def test_url_coincide_con_nombre_del_instalador():
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "OutputBaseFilename=Andromeda-Setup-{#AppVersion}" in iss and g.FILES["WIN"] == "Andromeda-Setup-{v}.exe"
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "Andromeda-macos.zip" in rel


def test_cli_escribe_archivos(tmp_path):
    s = tmp_path / "SHA256SUMS"; s.write_text(SUMS)
    assert g.main([str(s), "--out", str(tmp_path / "o")]) == 0
    assert (tmp_path / "o" / "andromeda.rb").exists()
