"""Contrato de la CLI de desarrollo desde otro directorio."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "cli/andromeda_cli.py"


def call(*args):
    return json.loads(subprocess.check_output([sys.executable, str(CLI), "studio", *args], cwd=ROOT.parent))


def test_map_and_declarations():
    for area in call("map").values():
        assert all((ROOT / path).is_file() for path in area["ui"] + area["backend"])
    assert any(r["path"] == "/api/improve/file" for r in call("routes", "improve")["items"])
    assert any(r["symbol"] == "CodeView" for r in call("symbols", "CodeView")["items"])
    assert call("routes", "--offset", "40")["items"]


def test_client(tmp_path):
    import os
    cfg = call("connect")["mcpServers"]["andromeda-studio"]
    requests = [
        ("initialize", {}), ("notifications/initialized", {}), ("tools/list", {}),
        ("tools/call", {"name": "andromeda_map", "arguments": {"query": "code"}}),
        ("tools/call", {"name": "andromeda_test"}),
        ("tools/call", {"name": "andromeda_symbols", "arguments": {"path": "/etc/passwd"}}),
        ("ping", {}),
    ]
    text = "".join(json.dumps(dict(jsonrpc="2.0", method=m, params=p, **({"id": i} if i != 1 else {})))+"\n"
                   for i, (m, p) in enumerate(requests))
    out = subprocess.check_output([cfg["command"], *cfg["args"]], cwd=tmp_path, env={**os.environ, **cfg["env"]}, input=text, text=True)
    replies = {r["id"]: r for r in map(json.loads, out.splitlines())}
    assert 1 not in replies and replies[0]["result"]["capabilities"] == {"tools": {}}
    assert {item["name"] for item in replies[2]["result"]["tools"]} == {
        "andromeda_map", "andromeda_symbols", "andromeda_routes", "andromeda_tools"}
    assert "CodeView" in replies[3]["result"]["content"][0]["text"]
    assert "error" in replies[4] and "error" in replies[5]
    assert replies[6]["result"] == {}


def test_studio_refreshes_edited_files(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT/"cli"))
    import andromeda_cli as cli
    folder = tmp_path/"backend/app/routes"
    folder.mkdir(parents=True)
    file = folder/"demo.py"
    file.write_text("def old_name(): pass")
    assert cli.studio_index(tmp_path, "symbols", "old_name")["total"] == 1
    file.write_text("def new_name(): pass")
    assert cli.studio_index(tmp_path, "symbols", "new_name")["total"] == 1
    assert cli.studio_index(tmp_path, "symbols", "old_name")["total"] == 0

def test_permissions_catalog(monkeypatch):
    # El catálogo simula un perfil nuevo, sin el consentimiento web de las demás pruebas.
    monkeypatch.delenv("ANDROMEDA_SEARCH_CONSENT_ASSUME", raising=False)
    monkeypatch.setattr("app.core.search_settings.consented", lambda: False)
    from app.agent.permission_matrix import calcular
    expected = calcular()
    rows = json.loads((ROOT/"docs/dev/studio-tools.json").read_text())
    assert len(rows)==len(expected)
    for row, real in zip(rows, expected, strict=True):
        assert {k:row[k] for k in real} == real, row["tool"]
        assert row["plan"] != "allow" or row["read_only"]
    assert call("tools","edit_file")["items"][0]["ask"]=="ask"


def test_studio_skips_links(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "cli"))
    import andromeda_cli as cli
    folder = tmp_path / "backend/app"
    folder.mkdir(parents=True)
    other = tmp_path / "outside"
    other.mkdir()
    source = other / "demo.py"
    source.write_text("def external_name(): pass", encoding="utf-8")
    (folder / "link.py").symlink_to(source)
    (folder / "directory").symlink_to(other, target_is_directory=True)
    assert cli.studio_index(tmp_path, "symbols", "external_name")["total"] == 0


def test_studio_pagination_and_new_paths(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "cli"))
    import andromeda_cli as cli

    folder = tmp_path / "backend/app"
    paths = [folder / name / f"{n}.py" for name in ("b", "b2", "a") for n in range(18)]
    paths.append(folder / "b.py")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def Mesa_demo(): pass")
    first = cli.studio_index(tmp_path, "symbols", "mesa_demo")
    second = cli.studio_index(tmp_path, "symbols", "MESA_DEMO", first["next"])
    assert second["next"] is None
    assert [r["file"] for r in first["items"] + second["items"]] == [
        p.relative_to(tmp_path).as_posix() for p in sorted(paths)]
    paths[0].rename(folder / "otro.py")
    assert cli.studio_index(tmp_path, "symbols", "mesa_demo")["total"] == len(paths)
