"""Regresiones encontradas durante la carga del 18 de diciembre."""

import json

import pytest

from app.agent import rag_tools
from app.agent.coerce import coerce_args
from app.core import projects
from app.core.project_rag import split_chunks
from app.core.rag_tool import DocIndex
from app.memory.profile import MemoryProfile


@pytest.mark.parametrize("operation", ["delete", "forget", "clear", "replace"])
def test_profile_removes_metadata(tmp_path, operation):
    path = tmp_path / "profile.json"
    profile = MemoryProfile(path)
    profile.upsert_fact("color", "Prefiere azul", origin="ai")
    profile.set_core(["color"])
    assert profile.get_core() == ["color"]
    if operation == "delete":
        assert profile.delete_fact("color")
    elif operation == "forget":
        assert profile.forget_matching("azul")
    elif operation == "replace":
        profile.replace_facts(["color"], {})
    else:
        profile.clear_facts()
    data = json.loads(path.read_text(encoding="utf-8"))
    for field in ("facts", "core", "origin", "meta"):
        assert "color" not in data.get(field, {})
    profile.upsert_fact("color", "Prefiere verde")
    assert not profile.get_core()
    assert "color" not in profile.get()["origin"]


def test_small_index():
    idx = DocIndex(split_chunks("datos.txt", "Marte es el planeta rojo."))
    original = idx._bm25
    assert idx.search("Marte")
    assert not idx.search("Júpiter")
    assert not idx.search("")
    assert idx._bm25 is original


def test_cache_bound(monkeypatch):
    monkeypatch.setattr(rag_tools, "_CACHE", {})
    for n in range(40):
        rag_tools._remember(str(n), n, ())
    assert len(rag_tools._CACHE) == rag_tools._CACHE_LIMIT
    assert "0" not in rag_tools._CACHE and "39" in rag_tools._CACHE


def test_save_alias(tmp_path, monkeypatch):
    alias = tmp_path / "alias"
    real = tmp_path / "actual"
    real.mkdir()
    alias.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(projects, "_data_dir", lambda: alias)
    assert projects.save_file("demo21", "a.txt", b"texto")["path"] == "a.txt"


def test_checklist_escaped():
    schema = {"properties": {"text": {"type": "string"}}}
    raw = r"Suma\n\n✓ Leer\n✱ Verificar C:\notas"
    assert (
        coerce_args("thread_checklist", schema, {"text": raw}).args["text"] == "Suma\n\n✓ Leer\n✱ Verificar C:\\notas"
    )
    assert coerce_args("other", schema, {"text": raw}).args["text"] == raw


@pytest.mark.parametrize("consent,private", [(False, False), (True, True), (True, False)])
def test_memory_diagnostics(tmp_path, monkeypatch, consent, private):
    from app.observability import diagnostics as diag

    events = []
    monkeypatch.setattr(diag, "_enabled", True)
    monkeypatch.setattr(diag, "content_logging_enabled", lambda: consent)
    monkeypatch.setattr(diag, "log", lambda *args, **kw: events.append((args, kw)))
    token = diag._incognito.set(private)
    try:
        MemoryProfile(tmp_path / "profile.json").upsert_fact("color", "Prefiere turquesa")
        assert events and events[-1][1]["private"]
        assert ("turquesa" in str(events)) == (consent and not private)
    finally:
        diag._incognito.reset(token)
