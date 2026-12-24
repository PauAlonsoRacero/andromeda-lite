"""AUD-S: un 'allow' del juez (modelo) nunca relaja ask→allow; un 'block' sí endurece."""
from app.core import guard


def test_juez_allow_no_relaja_ask():
    guard.set_judge(lambda u, c: {"decision": "allow", "motivo": "x"})
    try:
        r = guard.evaluate(["sube con fuerza"], "run_command", {"command": "git push --force"})
    finally:
        guard.set_judge(None)
    assert r.decision != "allow"


def test_juez_block_endurece():
    guard.set_judge(lambda u, c: {"decision": "block", "motivo": "x"})
    try:
        r = guard.evaluate(["sube con fuerza"], "run_command", {"command": "git push --force"})
    finally:
        guard.set_judge(None)
    assert r.decision == "deny"
