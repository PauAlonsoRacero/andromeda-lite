from app.agent.lint import lint_html
from app.agent.tool_prune import nombradas


def test_nav_reference():
    html = """<a href="#">Logo</a><script>document.getElementById('mainNav')</script>"""
    issues = lint_html(html, None)
    assert any("mainNav" in issue for issue in issues)
    assert any('href="#"' in issue for issue in issues)
    assert not any("mainNav" in issue for issue in lint_html('<nav id="mainNav"></nav>' + html, None))


def test_web_intent_respects_available_tools():
    schemas = [{"function": {"name": "web_search"}}]
    assert nombradas(schemas, "investiga en internet diseños") == {"web_search"}
    assert not nombradas([], "busca en internet diseños")
    assert not nombradas(schemas, "crea una página web")


def test_design_skill_explicit_selection_wins():
    from app.skills.router import Decision, Selection, prefer_web_search
    for reason in ("match", "capability", "explicit"):
        d = Decision(selected=[Selection("diseno-web", "Diseño web", reason)])
        prefer_web_search(d)
        assert bool(d.selected) == (reason == "explicit")
