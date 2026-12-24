"""C60: importar exportaciones de chats (ChatGPT, Claude, Gemini/Takeout). Ejemplos sintéticos: NO son exportaciones reales."""
import base64
import io
import json
import zipfile

import pytest

from app.chats.importers import ImportError_, parse_export


def _zip(**files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, v in files.items():
            # fecha fija: la hora actual iba al id de la prueba parametrizada y los workers de xdist veían ids distintos
            z.writestr(zipfile.ZipInfo(n.replace("__", "/"), date_time=(2026, 1, 1, 0, 0, 0)), v if isinstance(v, str) else json.dumps(v))
    return b.getvalue()


def _node(i, role, text, parent=None, children=(), **meta):
    return {"id": i, "parent": parent, "children": list(children),
            "message": None if role is None else {"author": {"role": role}, "create_time": 1_700_000_000.0 + len(i),
                                                  "content": {"content_type": "text", "parts": [text]}, "metadata": meta}}


GPT = [{"title": "Receta", "conversation_id": "c1", "create_time": 1_700_000_000.0, "update_time": 1_700_000_100.0, "current_node": "a2",
        "mapping": {"root": _node("root", None, "", children=["s"]),
                    "s": _node("s", "system", "oculto", "root", ["u1"]),
                    "u1": _node("u1", "user", "¿Cómo hago arroz?", "s", ["a1", "a1b"]),
                    "a1b": _node("a1b", "assistant", "RAMA DESCARTADA", "u1"),
                    "a1": _node("a1", "assistant", "Hierve agua.", "u1", ["u2"]),
                    "u2": _node("u2", "user", "¿Y la sal?", "a1", ["a2"]),
                    "a2": _node("a2", "assistant", "Una pizca.", "u2"),
                    "h": _node("h", "assistant", "oculto", "a2", is_visually_hidden_from_conversation=True)}}]

CLAUDE = [{"uuid": "u-1", "name": "Plan", "created_at": "2026-05-01T10:00:00Z", "updated_at": "2026-05-01T10:05:00Z",
           "chat_messages": [{"sender": "human", "text": "Hola", "created_at": "2026-05-01T10:00:00Z"},
                             {"sender": "assistant", "text": "", "content": [{"type": "text", "text": "Buenas"}, {"type": "tool_use"}],
                              "created_at": "2026-05-01T10:00:05Z"}]}]

GEM = [{"header": "Gemini Apps", "title": "Prompted ¿Qué es un kernel?", "time": "2026-06-01T09:00:00.000Z",
        "safeHtmlItem": [{"html": "<p>Es el núcleo &amp; más.</p><p>Fin</p>"}]}]


def test_chatgpt_sigue_la_rama_activa_y_omite_oculto():
    r = parse_export(_zip(**{"conversations.json": GPT}))
    assert r["source"] == "chatgpt" and len(r["conversations"]) == 1
    c = r["conversations"][0]
    assert [m["role"] for m in c["messages"]] == ["user", "assistant", "user", "assistant"]
    assert [m["content"] for m in c["messages"]] == ["¿Cómo hago arroz?", "Hierve agua.", "¿Y la sal?", "Una pizca."]
    assert c["title"] == "Receta" and c["createdAt"].endswith("Z") and c["messages"][0]["metadata"]["imported_from"] == "chatgpt"


def test_chatgpt_ciclo_en_el_arbol_no_cuelga():
    ciclo = [{"title": "x", "current_node": "a", "mapping": {"a": _node("a", "user", "hola", "b"), "b": _node("b", "assistant", "yo", "a")}}]
    r = parse_export(json.dumps(ciclo).encode())
    assert len(r["conversations"]) == 1


def test_claude():
    r = parse_export(json.dumps(CLAUDE).encode())
    c = r["conversations"][0]
    assert r["source"] == "claude" and [m["content"] for m in c["messages"]] == ["Hola", "Buenas"]


def test_gemini_avisa_de_limitaciones():
    r = parse_export(json.dumps(GEM).encode())
    c = r["conversations"][0]
    assert r["source"] == "gemini" and c["messages"][0]["content"] == "¿Qué es un kernel?"
    assert "Es el núcleo & más." in c["messages"][1]["content"] and r["warnings"]


def test_ids_estables_y_vacias_se_cuentan():
    a = parse_export(json.dumps(GPT + [{"title": "vacía", "mapping": {}}]).encode())
    b = parse_export(json.dumps(GPT).encode())
    assert a["conversations"][0]["id"] == b["conversations"][0]["id"] and a["skipped"] == 1


def test_zip_varias_partes_y_ruta_anidada():
    r = parse_export(_zip(**{"x__conversations-000.json": GPT, "x__conversations-001.json": [{**GPT[0], "conversation_id": "c2"}], "x__otro.json": {"a": 1}}))
    assert len(r["conversations"]) == 2


@pytest.mark.parametrize("raw", [b"no es json", b"{}", b"[1,2]", b"[]", _zip(**{"leeme.txt": "hola"}), b"PK\x03\x04roto"])
def test_entradas_invalidas(raw):
    with pytest.raises(ImportError_):
        parse_export(raw)


def test_zip_bomba_rechazado(monkeypatch):
    import app.chats.importers as imp
    monkeypatch.setattr(imp, "MAX_ZIP_TOTAL", 100)
    with pytest.raises(ImportError_, match="grande"):
        parse_export(_zip(**{"conversations.json": GPT}))


def test_contenido_html_no_se_interpreta():
    c = [{"uuid": "x", "name": "<img src=x onerror=alert(1)>", "chat_messages": [{"sender": "human", "text": "<script>1</script>"}]}]
    r = parse_export(json.dumps(c).encode())["conversations"][0]
    assert r["title"].startswith("<img") and r["messages"][0]["content"] == "<script>1</script>"      # texto plano: la interfaz ya escapa


def test_ruta_http(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        b64 = base64.b64encode(_zip(**{"conversations.json": GPT})).decode()
        prev = c.post("/api/chats/import?dry_run=true", json={"file_base64": b64}).json()
        assert prev["new"] == 1 and prev["imported"] == 0 and c.get("/api/chats").json()["conversations"] == []
        r = c.post("/api/chats/import", json={"file_base64": b64}).json()
        assert r["imported"] == 1 and r["source"] == "chatgpt"
        lista = c.get("/api/chats").json()["conversations"]
        assert len(lista) == 1 and lista[0]["messages"] == 4
        again = c.post("/api/chats/import", json={"file_base64": b64}).json()
        assert again["imported"] == 0 and again["already"] == 1
        assert c.post("/api/chats/import", json={"file_base64": "!!!"}).status_code == 400
        assert c.post("/api/chats/import", json={}).status_code == 400
        assert c.post("/api/chats/import", json={"file_base64": b64}, headers={"X-Andromeda-Token": ""}).status_code in (401, 403)


def test_ruta_respeta_el_tope_de_la_interfaz(tmp_path, monkeypatch):
    import app.routes.chats as rc
    from tests.test_desktop_path import _client
    monkeypatch.setattr(rc, "MAX_UI_CONVERSATIONS", 2)
    muchas = [{**CLAUDE[0], "uuid": f"u{i}", "name": f"c{i}", "updated_at": f"2026-05-0{i + 1}T10:00:00Z"} for i in range(4)]
    with _client(tmp_path, monkeypatch) as c:
        r = c.post("/api/chats/import", json={"file_base64": base64.b64encode(json.dumps(muchas).encode()).decode()}).json()
        assert r["found"] == 4 and r["imported"] == 2 and any("2 más recientes" in w for w in r["warnings"])
        lista = c.get("/api/chats").json()["conversations"]
        assert [x["title"] for x in lista] == ["c3", "c2"]                  # las más recientes, la última arriba
