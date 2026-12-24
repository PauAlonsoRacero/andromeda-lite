"""P53: instrucciones, plantillas y CI de seguridad del repositorio."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_md_y_plantillas():
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert len(claude.splitlines()) <= 120 and "Invariantes" in claude
    for f in (".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/hallazgo.md",
              "docs/postmortem-TEMPLATE.md"):
        assert (ROOT / f).exists(), f


def test_ci_de_seguridad_bloqueante():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "|| true" not in ci and "bandit" in ci and "pip-audit" in ci and "npm audit" in ci
    usos = re.findall(r"uses:\s*([^\s#]+)", ci)
    assert usos and all(re.search(r"@[0-9a-f]{40}$", u) for u in usos), "acciones fijadas por SHA"
