import pytest
from app.core.m12_rag import *


def test_219():
    vec = {"a": [1], "b": [2], "c": None}
    idx = {}
    h = IndexHealth(vec, lambda v, k: [x for x, y in vec.items() if y == v][:k], lambda bad: vec.update({b: [9] for b in bad}))
    r = h.probe()
    assert r["state"] == "reparando" and h.http_status() == 503
    assert h.heal()["state"] == "listo" and h.http_status() == 200


def test_214():
    assert precheck("pdf", ["", " "], 1000)["ok"] is False
    p = precheck("pdf", ["x" * 100], 4000)
    assert p["ok"] and p["est_tokens"] == 1000 and p["est_seconds"] > 0
    assert list_extractors({"a": True, "b": False}) == ["a"]


def test_221_222():
    assert all(len(c) <= 20 for c in chunk_fixed("x" * 100, 20))
    t = "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | x |" for i in range(7))
    ch = chunk_table(t)
    assert len(ch) == 3 and all(c.startswith("| a | b |") for c in ch)
    rows = compare_strategies({"d": "x" * 50}, {"p": lambda t: [t], "g": lambda t: chunk_fixed(t, 10)}, lambda c: {"mrr": 0.9 if len(c["d"]) > 1 else 0.5, "recall": 0.5})
    assert rows[0]["strategy"] == "g"
    e = enrich_with_headings("texto", ["A", "B"])
    assert e["indexed"].startswith("A > B") and e["display"] == "texto" and keep_enrichment(0.5, 0.6) and not keep_enrichment(0.5, 0.5)


def test_224_227():
    sch = {"autor": {"ana"}, "año": {2020}}
    assert validate_filter({"autor": ["ana", "x"], "año": 1999, "zzz": 1}, sch) == {"autor": ["ana"]}
    r, f = filtered_search(lambda q, fl: [] if fl else ["doc"], "q", {"autor": ["ana"]})
    assert r == ["doc"] and f == {}
    assert validate_grounding({"fragments": [{"id": "x"}]}, {"y"})["ok"] is False
    assert validate_grounding(None, set())["note"] == "sin respaldo"
    assert validate_grounding({"fragments": [{"id": "y"}]}, {"y"})["grounded"]


def test_202_225_209():
    pages = ["# Intro\ntexto", "más", "# Métodos\nx", "y", "# Fin\nz"]
    tree = build_tree(pages)
    assert [n["title"] for n in tree] == ["Intro", "Métodos", "Fin"] and tree[0]["end"] == 3 and tree[-1]["end"] == 5
    r = read_pages(pages, 3, 4)
    assert r["cite"] == [{"page": 3}, {"page": 4}]
    assert citation("d", None)["page"] is None and citation("d", 3, "H")["open_page"]
    s = ChunkStore({"c1": "viejo"})
    assert s.edit("c1", "nuevo")["origin"] == "editado por el usuario" and s.cur["c1"] == "nuevo"
    assert s.revert("c1") and s.cur["c1"] == "viejo" and not s.revert("c1")


def test_226():
    docs = {"a": "hola", "b": "hola hola", "c": "x"}
    assert run_aggregation("result = sum(1 for d in docs.values() if 'hola' in d)", docs)["result"] == 2
    for bad in ("import os", "result = open('x')", "__import__('os')"):
        with pytest.raises(PermissionError):
            run_aggregation(bad, docs)


def test_239_206():
    v = validate_concepts([{"type": "number", "value": 3, "page": 1, "paragraph": 0}, {"type": "number", "value": "x", "page": 1, "paragraph": 0}, {"type": "text", "value": "a", "page": 1, "paragraph": 9}], 2)
    assert len(v["items"]) == 1 and len(v["rejected"]) == 2
    assert table_rows_with_header(["a", "b"], [["1", "2"]]) == [{"a": "1", "b": "2"}]
    assert needs_clarification("eso, ¿cómo?", "") and not needs_clarification("eso", "hablamos de SQL")
    assert len(split_questions("¿Qué es una vista? ¿Cómo se crea un índice? ¿Qué es un trigger?")) == 3 and split_questions("hola") == ["hola"]


def test_203_204():
    m = Memory()
    m.save("Pau vive en Badalona", "chat1")
    assert m.recall("Badalona") and "sin LLM" in m.mode(False)
    assert m.complete(lambda t: ["Pau"]) == 1 and m.complete(lambda t: ["otra"]) == 0 and m.items[0]["entities"] == ["Pau"]
    out = export_jsonl(m.items + [{"text": "sin origen", "source": ""}])
    r = import_jsonl(out + "\nno-json")
    assert len(r["accepted"]) == 1 and len(r["quarantine"]) == 2
