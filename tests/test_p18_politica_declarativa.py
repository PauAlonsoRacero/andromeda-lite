"""P18: política declarativa por herramienta, en el nivel 0 del pipeline y en el motor del agente."""
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import permissions as P, policy_decl as pd

RAIZ = Path(__file__).resolve().parents[1]


def pol(d):
    return pd.DeclPolicy.from_dict(d)


def test_ejemplos_pasan_sus_casos():
    r = subprocess.run([sys.executable, str(RAIZ / "cli" / "andromeda_cli.py"), "policy", "test",
                        str(RAIZ / "config/policies/proyecto-web.yaml"), "--cases", str(RAIZ / "config/policies/casos-proyecto-web.yaml")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    for f in ("estricto", "solo-lectura"):
        assert pd.load_file(RAIZ / f"config/policies/{f}.yaml") is not None


def test_solo_lectura_deniega_lo_demas():
    p = pd.load_file(RAIZ / "config/policies/solo-lectura.yaml")
    assert p.evaluate("read_file", {"path": "a"}).action is None
    assert p.evaluate("write_file", {"path": "a"}).action == "deny"


def test_max_bytes_y_extensiones():
    p = pol({"tools": {"write_file": {"paths": ["docs/**"], "extensions": [".md"], "max_bytes": 10}}})
    assert p.evaluate("write_file", {"path": "docs/a.md", "content": "hola"}).action is None
    assert p.evaluate("write_file", {"path": "docs/a.md", "content": "x" * 11}).action == "deny"
    assert p.evaluate("write_file", {"path": "docs/a.py", "content": "x"}).action == "deny"


@pytest.mark.parametrize("url", ["http://127.0.0.1:8771/api", "http://10.0.0.5/x", "http://169.254.169.254/", "http://router.local/"])
def test_ips_privadas_y_link_local(url):
    assert pol({"tools": {"fetch_url": {"block_private": True}}}).evaluate("fetch_url", {"url": url}).action == "deny"


def test_en_el_nivel_0_del_pipeline():
    p = P.Policy(network=P.Network.ON, decl=pol({"tools": {"write_file": {"paths": ["src/**"]}}}))
    d = P.decide(P.ToolCall("model", "write_file", {"path": "otra/x.py", "content": "y"}), p)
    assert d.kind == "deny" and d.reason.startswith("acción no permitida por la política: write_file.paths")
    d2 = P.decide(P.ToolCall("model", "write_file", {"path": "src/x.py", "content": "y"}), p)
    assert d2.kind != "deny"


def test_politica_no_concede():
    """«allow» = la política no se opone: el pipeline sigue (aquí, Sin red sigue denegando)."""
    p = P.Policy(network=P.Network.OFF, decl=pol({"tools": {"fetch_url": "allow"}}))
    assert P.decide(P.ToolCall("model", "fetch_url", {"url": "https://x.org"}, host="x.org"), p).kind == "deny"


def test_yaml_invalido_no_abre_nada(tmp_path, monkeypatch):
    (tmp_path / "policy.yaml").write_text("tools: {write_file: conceder}")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    pol_ = P.current_policy()
    assert pol_.decl.default == "ask"


def test_motor_del_agente_usa_la_politica(tmp_path):
    from app.agent.permissions import PermissionEngine
    from app.agent.registry import build_registry
    from app.core.workspace import Workspace
    (tmp_path / ".andromeda").mkdir()
    (tmp_path / ".andromeda" / "policy.yaml").write_text("tools:\n  write_file: {paths: ['docs/**']}\n")
    eng = PermissionEngine(build_registry(), Workspace(tmp_path), mode="accept_edits")
    d = eng.decide("write_file", {"path": "src/a.py", "content": "x"})
    assert d.action == "deny" and "política" in d.reason
