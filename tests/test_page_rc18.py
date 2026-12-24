import pytest

from app.artifacts.tools import prepare_editor_patch


def test_page_preserves_multiline_html():
    markup = "<style>\n\tp { color: red }\r\n</style><p>Hola</p>"
    raw = '[{"op":"set","path":"/html","value":"' + markup + '"}]'
    args = {"ops": raw, "base_revision": 9}
    prepared, error = prepare_editor_patch(args, kind="page")
    assert not error
    assert prepared == {"ops": [{"op": "set", "path": "/html", "value": markup}], "base_revision": 9}
    assert args["ops"] == raw
    assert prepare_editor_patch(args, kind="docs")[1]


@pytest.mark.parametrize("raw", [
    '[{"op":"set","path":"/html","value":"a\nb"}',
    '[{"op":"set","path":"/title","value":"a\nb"}]',
    '[{"op":"set","path":"/html","value":"a\x00b"}]',
    '[{"op":"set","path":"/title","path":"/html","value":"x"}]',
    '[{"op":"set","path":"/html","value":"a\nb"},{"op":"remove"}]',
])
def test_reject_ambiguous_page(raw):
    assert prepare_editor_patch({"ops": raw}, kind="page")[1]
