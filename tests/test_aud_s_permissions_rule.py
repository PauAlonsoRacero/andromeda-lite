"""AUD-S: Rule.matches no se esquiva con `..`/`//`; allow no casa con rutas que escapan."""
from app.agent.permissions import parse_rule


def test_allow_no_casa_con_traversal():
    r = parse_rule("allow: write_file(docs/**)")
    assert r.matches("write_file", {"path": "docs/a.md"})
    assert not r.matches("write_file", {"path": "docs/../src/x.py"})


def test_block_casa_tras_colapsar():
    r = parse_rule("block: write_file(secrets/**)")
    assert r.matches("write_file", {"path": "docs/../secrets/k"})
    assert r.matches("write_file", {"path": "secrets//k"})
    assert r.matches("write_file", {"path": "SECRETS/k"})
