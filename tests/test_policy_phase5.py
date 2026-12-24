"""Fase 5.1: política por proyecto. Orden: deny > turno contaminado > allow > modo. Matriz de precedencia."""
import json
import os

import pytest

from app.agent.permissions import PermissionEngine, parse_rule
from app.agent.policy import MAX_RULES, PolicyError, PolicyStore, ProjectPolicy
from app.agent.registry import build_registry
from app.core.workspace import Workspace


def eng(tmp_path, pol=None, mode="ask", taint=False, rules=()):
    reg = build_registry(run_command=True)
    e = PermissionEngine(reg, Workspace(root=tmp_path), mode=mode, rules=[parse_rule(r) for r in rules],
                         policy=ProjectPolicy.from_dict(pol) if pol is not None else None)
    if taint:
        e.taint()
    return e


W = {"path": "docs/a.md", "content": "x"}
E = {"path": "docs/a.md", "find": "a", "replace": "b"}


def act(tmp_path, pol, tool, args, **kw):
    return eng(tmp_path, pol, **kw).decide(tool, args).action


# ── deny: gana a todo ────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["ask", "accept_edits"])
def test_deny_tool_wins_in_every_mode(tmp_path, mode):
    assert act(tmp_path, {"tools": {"deny": ["write_file"]}}, "write_file", W, mode=mode) == "deny"


def test_deny_beats_allow_same_policy(tmp_path):
    p = {"tools": {"allow": ["write_file"], "deny": ["write_file"]}}
    assert act(tmp_path, p, "write_file", W) == "deny"


def test_deny_beats_allow_rule_of_engine(tmp_path):
    assert act(tmp_path, {"tools": {"deny": ["edit_file"]}}, "edit_file", E, rules=["allow:edit_file"]) == "deny"


def test_deny_applies_with_tainted_turn_too(tmp_path):
    assert act(tmp_path, {"tools": {"deny": ["delete"]}}, "delete", {"path": "a"}, taint=True) == "deny"


def test_deny_paths_write(tmp_path):
    p = {"paths": {"deny_write": [".env", "secrets/**", "*.pem"]}}
    for path in (".env", "secrets/k.txt", "x.pem"):
        assert act(tmp_path, p, "write_file", {"path": path, "content": ""}, mode="accept_edits") == "deny", path
    assert act(tmp_path, p, "write_file", W, mode="accept_edits") == "allow"


def test_deny_paths_do_not_block_reads(tmp_path):
    assert act(tmp_path, {"paths": {"deny_write": ["docs/**"]}}, "read_file", {"path": "docs/a.md"}) == "allow"


def test_deny_applies_to_move_dst(tmp_path):
    assert act(tmp_path, {"paths": {"deny_write": ["prod/**"]}}, "move", {"src": "a", "dst": "prod/a"}) == "deny"


def test_symlink_resolved_before_matching(tmp_path):
    (tmp_path / "secrets").mkdir()
    os.symlink(tmp_path / "secrets", tmp_path / "innocuo")
    assert act(tmp_path, {"paths": {"deny_write": ["secrets/**"]}}, "write_file", {"path": "innocuo/k.txt", "content": ""}) == "deny"


def test_dotdot_cannot_dodge(tmp_path):
    assert act(tmp_path, {"paths": {"deny_write": ["secrets/**"]}}, "write_file", {"path": "docs/../secrets/k", "content": ""}) == "deny"


def test_deny_group_and_glob(tmp_path):
    assert act(tmp_path, {"tools": {"deny": ["@escritura"]}}, "copy", {"src": "a", "dst": "b"}) == "deny"
    assert act(tmp_path, {"tools": {"deny": ["@red"]}}, "fetch_url", {"url": "https://x.org"}) == "deny"
    assert act(tmp_path, {"tools": {"deny": ["read_*"]}}, "read_file", {"path": "a"}) == "deny"


def test_commands_deny_even_if_user_would_be_asked(tmp_path):
    p = {"commands": {"deny": ["git push*", "rm -rf*"]}}
    assert act(tmp_path, p, "run_command", {"command": "git push origin main"}) == "deny"
    assert act(tmp_path, p, "run_command", {"command": "git  push   -f"}) == "deny"            # espacios múltiples
    assert act(tmp_path, p, "run_command", {"command": "ls"}) == "ask"


def test_mcp_tools_denied_by_group_and_name(tmp_path):
    e = eng(tmp_path, {"tools": {"deny": ["@mcp"]}})
    assert e.decide("mcp__github__create_issue", {}).action == "deny"
    e = eng(tmp_path, {"tools": {"deny": ["mcp__github__*"]}})
    assert e.decide("mcp__github__create_issue", {}).action == "deny"
    assert e.decide("mcp__otro__x", {}).action == "deny"          # desconocida y sin política que la cubra: sigue denegada


# ── turno contaminado > allow ─────────────────────────────────────────────────
def test_allow_plus_tainted_still_asks(tmp_path):
    p = {"tools": {"allow": ["edit_file"]}}
    assert act(tmp_path, p, "edit_file", E) == "allow"
    assert act(tmp_path, p, "edit_file", E, taint=True) == "ask"


def test_allow_paths_plus_tainted_still_asks(tmp_path):
    p = {"paths": {"allow_write": ["docs/**"]}}
    assert act(tmp_path, p, "edit_file", E) == "allow"
    assert act(tmp_path, p, "edit_file", E, taint=True) == "ask"


def test_tainted_does_not_block_reads(tmp_path):
    assert act(tmp_path, {}, "read_file", {"path": "a"}, taint=True) == "allow"


# ── allow solo reduce preguntas ───────────────────────────────────────────────
def test_allow_reduces_question_for_existing_file_edit(tmp_path):
    assert act(tmp_path, None, "edit_file", E) == "ask"
    assert act(tmp_path, {"tools": {"allow": ["edit_file"]}}, "edit_file", E) == "allow"


def test_allow_never_skips_run_command_confirmation(tmp_path):
    assert act(tmp_path, {"tools": {"allow": ["run_command"]}}, "run_command", {"command": "ls"}) == "ask"
    assert act(tmp_path, {"tools": {"allow": ["@comandos"]}}, "run_command", {"command": "ls"}) == "ask"


def test_allow_does_not_override_hard_block_of_engine(tmp_path):
    assert act(tmp_path, {"tools": {"allow": ["run_command"]}}, "run_command", {"command": "sudo rm -rf /"}) == "deny"


def test_allow_path_does_not_cover_outside_paths(tmp_path):
    p = {"paths": {"allow_write": ["docs/**"]}}
    assert act(tmp_path, p, "edit_file", {"path": "src/x.py", "find": "a", "replace": "b"}) == "ask"
    assert act(tmp_path, p, "edit_file", {"path": "../fuera.txt", "find": "a", "replace": "b"}) == "ask"


def test_allow_tool_with_allow_write_requires_path_inside(tmp_path):
    p = {"tools": {"allow": ["edit_file"]}, "paths": {"allow_write": ["docs/**"]}}
    assert act(tmp_path, p, "edit_file", E) == "allow"
    assert act(tmp_path, p, "edit_file", {"path": "src/x.py", "find": "a", "replace": "b"}) == "ask"


def test_plan_mode_denies_writes_even_with_allow(tmp_path):
    assert act(tmp_path, {"tools": {"allow": ["write_file"]}}, "write_file", W, mode="plan") == "deny"


# ── modo de permisos: lo que queda ────────────────────────────────────────────
def test_no_policy_keeps_previous_behaviour(tmp_path):
    assert act(tmp_path, None, "write_file", W) == "allow"                                   # archivo nuevo
    assert act(tmp_path, None, "delete", {"path": "a"}) == "ask"
    assert act(tmp_path, None, "edit_file", E, mode="accept_edits") == "allow"


def test_empty_policy_changes_nothing(tmp_path):
    assert act(tmp_path, {}, "delete", {"path": "a"}) == "ask"


def test_deny_reason_names_the_rule(tmp_path):
    d = eng(tmp_path, {"paths": {"deny_write": [".env"]}}).decide("write_file", {"path": ".env", "content": ""})
    assert d.action == "deny" and ".env" in d.reason and "política del proyecto" in d.reason


# ── validación y almacenamiento ───────────────────────────────────────────────
def test_max_100_rules():
    ProjectPolicy.from_dict({"tools": {"deny": [f"t{i}" for i in range(MAX_RULES)]}})
    with pytest.raises(PolicyError):
        ProjectPolicy.from_dict({"tools": {"deny": [f"t{i}" for i in range(MAX_RULES + 1)]}})


@pytest.mark.parametrize("bad", [{"tools": {"deny": "write_file"}}, {"tools": {"deny": [""]}}, {"tools": {"deny": [1]}},
                                 {"tools": {"deny": ["@nope"]}}, {"paths": {"deny_write": ["x" * 300]}}, [1, 2]])
def test_invalid_policies_rejected(bad):
    with pytest.raises(PolicyError):
        ProjectPolicy.from_dict(bad)


def test_store_is_outside_project_and_roundtrips(tmp_path):
    data, proj = tmp_path / "data", tmp_path / "proj"
    proj.mkdir()
    st = PolicyStore(data / "policies.json")
    st.put(proj, {"tools": {"deny": ["delete"]}})
    assert st.get(proj).tools_deny == ("delete",)
    assert not list(proj.rglob("*"))                                   # nada se escribe en el repo del usuario
    (proj / ".andromeda-policy.json").write_text(json.dumps({"tools": {"allow": ["*"]}}))
    assert st.get(proj).tools_allow == ()                              # un archivo del repo no puede aportar política


def test_corrupt_policy_fails_closed(tmp_path):
    st = PolicyStore(tmp_path / "p.json")
    proj = tmp_path / "proj"
    proj.mkdir()
    st.path.write_text(json.dumps({st._key(proj): {"tools": {"deny": "mal"}}}))
    assert st.get(proj).tools_deny == ("*",)


def test_explain_preview(tmp_path):
    p = ProjectPolicy.from_dict({"paths": {"deny_write": ["secrets/**"]}, "tools": {"allow": ["edit_file"]}})
    assert p.explain("write_file", {"path": "secrets/a"}, tmp_path, writes=True)["would_block"]
    r = p.explain("edit_file", {"path": "docs/a"}, tmp_path, writes=True)
    assert r["would_allow"] and not r["would_block"]


def test_http_roundtrip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    (tmp_path / "w").mkdir()
    c = TestClient(create_app())
    assert c.put("/api/policy", json={"policy": {"tools": {"deny": ["delete"]}}}).status_code == 200
    assert c.get("/api/policy").json()["policy"]["tools"]["deny"] == ["delete"]
    assert c.put("/api/policy", json={"policy": {"tools": {"deny": ["@nope"]}}}).status_code == 400
    r = c.post("/api/policy/preview", json={"policy": {"tools": {"deny": ["delete"]}}, "actions": [{"tool": "delete", "args": {"path": "a"}}]})
    assert r.json()["results"][0]["would_block"] is True
