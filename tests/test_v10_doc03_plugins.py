"""DOC-03: los ejemplos de docs/plugins/ pasan el validador (y las variantes rotas que la guía describe, fallan)."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EJ = ROOT / "docs/plugins/ejemplos"
sys.path.insert(0, str(ROOT / "backend"))
from app.packages import digest, validate_catalog, validate_package  # noqa: E402


def test_ejemplos_validos():
    for n in ("notas", "estilo-claude"):
        r = validate_package(EJ / n)
        assert r["ok"] and not r["errors"] and not r["warnings"], (n, r)
    assert validate_package(EJ / "estilo-claude")["format"] == "claude"
    assert validate_package(EJ / "notas")["format"] == "andromeda"


def test_catalogo_valido_y_con_la_huella_vigente():
    m = json.loads((EJ / "marketplace.json").read_text(encoding="utf-8"))
    assert validate_catalog(m) == []
    assert m["packages"][0]["sha256"] == digest(EJ / "notas"), "la huella del catálogo quedó desfasada: recalcúlala"


def test_instalacion_por_cli_con_huella(tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "cli"))
    import andromeda_cli as cli
    rc = cli.cmd_plugin(["install", f"{EJ / 'marketplace.json'}/notas", "--yes"], data_dir=tmp_path)
    assert rc == 0 and "authorize notas" in capsys.readouterr().out
    assert cli.cmd_plugin(["validate", str(EJ / "notas")], data_dir=tmp_path) == 0


def _copia(tmp_path, nombre="notas"):
    d = tmp_path / nombre
    shutil.copytree(EJ / nombre, d)
    return d


@pytest.mark.parametrize("cambio,texto", [
    (lambda m: m.update(name="Mal Nombre"), "name"),
    (lambda m: m.update(version="1"), "semver"),
    (lambda m: m["permissions"].update(tools=["*"]), "excesivos"),
    (lambda m: m["permissions"].update(network="allowlist"), "allowlist"),
    (lambda m: m["components"].update(hooks=[{"event": "pre_tool", "type": "http"}]), "hook no permitido"),
    (lambda m: m["components"].update(skills=["no-existe"]), "SKILL.md"),
])
def test_variantes_rotas_fallan_por_lo_que_dice_la_guia(tmp_path, cambio, texto):
    d = _copia(tmp_path)
    f = d / "andromeda-plugin.json"
    m = json.loads(f.read_text(encoding="utf-8"))
    cambio(m)
    f.write_text(json.dumps(m), encoding="utf-8")
    r = validate_package(d)
    assert not r["ok"] and any(texto in e for e in r["errors"]), r["errors"]


def test_conector_sin_version_fijada_se_rechaza(tmp_path):
    d = _copia(tmp_path)
    (d / "mcp.yaml").write_text('servers:\n  x:\n    command: npx\n    args: ["-y", "@modelcontextprotocol/server-filesystem", "."]\n', encoding="utf-8")
    assert not validate_package(d)["ok"]


def test_plugin_de_claude_con_hooks_y_agents_se_lista_como_no_compatible(tmp_path):
    d = _copia(tmp_path, "estilo-claude")
    (d / "hooks").mkdir()
    (d / "agents").mkdir()
    r = validate_package(d)
    assert len(r["unsupported"]) == 2


def test_la_guia_solo_enlaza_ejemplos_que_existen():
    t = (ROOT / "docs/plugins/README.md").read_text(encoding="utf-8")
    for ruta in re.findall(r"\]\((ejemplos/[^)#]+)\)", t):
        assert (ROOT / "docs/plugins" / ruta).exists(), ruta
