"""Recursos seleccionados de fábrica y ejemplos comprobables."""
import json
from pathlib import Path

import pytest

from app.agent.skill_tools import register_skill_tools
from app.agent.tools import ToolContext, ToolRegistry
from app.core.workspace import Workspace
from app.skills.depth import select_body
from app.skills.loader import SkillRegistry


@pytest.mark.parametrize("sid,key", [
    ("debugging", "carrera"), ("refactoring", "contrato"), ("code-review", "impacto"),
    ("test-writing", "fronteras"), ("data-analysis", "tasas"), ("technical-writing", "cambios"),
    ("api-design", "cursor"), ("crear-pagina-web", "adaptacion"),
])
def test_resources(tmp_path, sid, key):
    base = Path(__file__).resolve().parents[1] / "config/skills"
    registry = SkillRegistry(base)
    registry.reload()
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": registry})
    tools = ToolRegistry()
    register_skill_tools(tools)
    body = tools.call("use_skill", {"name": sid}, ctx)
    for path in (f"references/{key}.md", f"assets/{key}.json"):
        assert path in select_body(body, "compacto")
        content = (base / sid / path).read_text().strip()
        assert content not in body
        assert content in tools.call("skill_resource", {"name": sid, "file": path}, ctx)
    d = json.loads(content)
    expected = d["expected"]
    if key == "tasas":
        rows = set(map(tuple, d["rows"]))
        total = sum(n for _, _, n in rows)
        assert expected == dict(total=total, duplicates=len(d["rows"])-len(rows),
                                undefined=[k for k, _, n in rows if not n],
                                rate=sum(x for _, x, _ in rows)/total)
    elif key == "fronteras":
        assert expected["valid"] == [t < d["expires_ms"] for t in d["now_ms"]]
    elif key == "cursor":
        rows, n = sorted(d["rows"]), d["size"]
        pages, cursors = [], []
        while rows:
            page = rows[:n]
            pages.append([k for _, k in page])
            rows = [r for r in rows if r > page[-1]]
            cursors.append(page[-1] if rows else None)
        assert expected == dict(pages=pages, next=cursors)
    elif key == "adaptacion":
        assert expected["overflow"] == [w for w, s in zip(d["widths"], d["scrollWidths"], strict=True) if s > w]
        assert expected["focusFailure"] == [w for w, f in zip(d["widths"], d["focusVisible"], strict=True) if not f]
    elif key == "impacto":
        before = [20 if v is None else v for v in d["inputs"]]
        after = [v or 20 for v in d["inputs"]]
        assert expected == dict(before=before, after=after,
                                regression=[v for v, a, b in zip(d["inputs"], before, after, strict=True) if a != b])
    elif key == "contrato":
        state = d["initial"]
        states, effects = [], []
        for action in d["actions"]:
            new = "closed" if action == "close" else "open"
            if new != state:
                effects.append("closed" if new == "closed" else "opened")
            states.append(new)
            state = new
        assert expected == dict(states=states, effects=effects)
    elif key == "carrera":
        pending, history = [], {}
        for event in d["events"]:
            op, key_id = event.split()
            if op == "send":
                active = key_id
                pending.append(key_id)
            else:
                pending.remove(key_id)
                history[key_id] = [key_id]
        assert expected == dict(active=active, pending=pending, history=history)
    else:
        changes = dict(d["changes"])
        assert expected["publish"] == ["c"]
        assert all(flag in changes["c"] for flag in expected["migration"])
