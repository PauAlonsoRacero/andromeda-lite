"""Ola 6 (frontend D): GET /api/uistate con `exclude_chats` y resúmenes perezosos; compatible hacia atrás."""
from tests.test_chats_f53 import _client, _conv

KEY = "andromeda_conversations"


def test_get_all_exclude_chats_y_compat(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        c.put(f"/api/uistate/{KEY}", json={"value": [_conv("a")]})
        c.put("/api/uistate/andromeda_lang", json={"value": "es"})
        assert KEY in c.get("/api/uistate").json()["state"]                       # sin parámetro: igual que antes
        st = c.get("/api/uistate", params={"exclude_chats": "1"}).json()["state"]
        assert KEY not in st and st["andromeda_lang"] == "es"
        assert KEY in c.get("/api/uistate", params={"exclude_chats": "0"}).json()["state"]


def test_resumenes_sin_mensajes_con_extra_ligero(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        conv = _conv("a", kind="code", archived=True)
        c.put(f"/api/uistate/{KEY}", json={"value": [conv]})
        r = c.get(f"/api/uistate/{KEY}", params={"summary": "1"}).json()
        assert r["summary"] is True
        s = next(x for x in r["value"] if x["id"] == "a")            # por id: el almacén puede traer chats de otros tests
        assert s["id"] == "a" and s["summary"] is True and s["messages"] == [] and s["messageCount"] == 2
        assert s["kind"] == "code" and s["archived"] is True and s["title"] == "Coche" and s["favorite"] is True
        # sin `summary`: conversaciones completas (contrato antiguo intacto)
        full = next(x for x in c.get(f"/api/uistate/{KEY}").json()["value"] if x["id"] == "a")
        assert len(full["messages"]) == 2 and "summary" not in full
        assert len(c.get("/api/chats/a").json()["messages"]) == 2
