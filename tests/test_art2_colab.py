"""ART2-006/008/009/010 (A4): bloques con id, diff y deshacer por revisión, selección dirigida y comentarios anclados.
Temporales y sin proveedor real: solo el almacén de artefactos y el router de colaboración."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.artifacts import comments as cm
from app.artifacts import diff_rev as dr
from app.artifacts import selection as sel
from app.artifacts.kinds import docs as dk
from app.artifacts.store import ArtifactError, ArtifactStore, Conflict
from app.routes import art_collab as ac


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def _doc(n=8):
    return {"title": "Informe", "blocks": [{"type": "paragraph", "text": f"párrafo {i + 1}"} for i in range(n)]}


def _with_ids(st, n=8):
    a = st.create("docs", "d", _doc(n))
    return st.patch(a["id"], 1, [{"op": "blocks_ensure_ids"}], actor="system")


def _ids(art):
    return [b["id"] for b in art["content"]["blocks"]]


def _texts(art):
    return [b["text"] for b in art["content"]["blocks"]]


# ── ART2-006 ──
def test_ensure_ids_da_ids_unicos_y_estables(st):
    a = _with_ids(st)
    ids = _ids(a)
    assert len(ids) == len(set(ids)) == 8 and all(dk.BLOCK_ID.match(i) for i in ids) and a["revision"] == 2
    assert _texts(a)[2] == "párrafo 3"


def test_documento_antiguo_sin_ids_no_cambia_de_comportamiento(st):
    a = st.create("docs", "d", _doc(3))
    b = st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "x"}])
    assert "id" not in b["content"]["blocks"][0]
    with pytest.raises(ValueError, match="ids de bloque"):
        st.patch(a["id"], 2, [{"op": "block_delete", "id": "b123456"}])


def test_ids_repetidos_se_rechazan(st):
    a = st.create("docs", "d", _doc(2))
    with pytest.raises(ValueError, match="repetidos"):
        st.patch(a["id"], 1, [{"op": "set", "path": "/blocks", "value": [
            {"type": "paragraph", "text": "a", "id": "bdup0001"}, {"type": "paragraph", "text": "b", "id": "bdup0001"}]}])


def test_usuario_edita_3_y_agente_edita_7_ambos_se_aplican(st):
    a = _with_ids(st)
    ids = _ids(a)
    u = ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[2], "fields": {"text": "del usuario"}}], actor="user")
    g = ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[6], "fields": {"text": "del agente"}}], actor="agent")   # base vieja
    assert u["revision"] == 3 and g["revision"] == 4
    assert _texts(g)[2] == "del usuario" and _texts(g)[6] == "del agente"


def test_ambos_editan_el_3_conflicto_explicito_y_nada_se_pierde(st):
    a = _with_ids(st)
    ids = _ids(a)
    ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[2], "fields": {"text": "usuario"}}], actor="user")
    with pytest.raises(Conflict) as e:
        ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[2], "fields": {"text": "agente"}}], actor="agent")
    assert e.value.paths == [["blocks", ids[2]]]
    assert _texts(st.get(a["id"]))[2] == "usuario"                       # el estado no cambió
    assert len(st.conflicts(a["id"])) == 1
    r = st.resolve(a["id"], e.value.conflict_id, "mine", actor="user")  # «mía»: se aplica sobre lo actual, resolviendo el id
    assert _texts(r)[2] == "agente"


def test_rebase_por_id_aunque_otro_inserte_y_borre_antes(st):
    a = _with_ids(st)
    ids = _ids(a)
    # el usuario inserta uno al principio y borra el 2.º: los índices se desplazan
    st.patch(a["id"], 2, [{"op": "block_insert", "after": None, "block": {"type": "paragraph", "text": "nuevo"}}, {"op": "block_delete", "id": ids[1]}], actor="user")
    g = ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[6], "fields": {"text": "agente 7"}}], actor="agent")
    t = _texts(g)
    assert t[0] == "nuevo" and "párrafo 2" not in t and "agente 7" in t and t.index("agente 7") == 6 - 1 + 1 and len(t) == 8


def test_editar_un_bloque_borrado_por_otro_es_conflicto(st):
    a = _with_ids(st)
    ids = _ids(a)
    st.patch(a["id"], 2, [{"op": "block_delete", "id": ids[4]}], actor="user")
    with pytest.raises(Conflict):
        ac.apply_block_ops(st, a["id"], 2, [{"op": "block_set", "id": ids[4], "fields": {"text": "x"}}], actor="agent")


def test_ruta_con_id_en_el_parche_normal_del_agente(st):
    a = _with_ids(st)
    ids = _ids(a)
    b = st.patch(a["id"], 2, [{"op": "set", "path": f"/blocks/{ids[3]}/text", "value": "por id"}], actor="agent")
    assert _texts(b)[3] == "por id"
    with pytest.raises(ValueError, match="no existe"):
        st.patch(a["id"], 3, [{"op": "set", "path": "/blocks/bnoexiste1/text", "value": "x"}])


def test_insertar_mover_y_borrar_por_bloque(st):
    a = _with_ids(st, 4)
    ids = _ids(a)
    b = st.patch(a["id"], 2, [{"op": "block_insert", "after": ids[0], "block": {"type": "heading", "level": 2, "text": "H"}},
                              {"op": "block_move", "id": ids[3], "after": None}, {"op": "block_delete", "id": ids[1]}])
    t = [x.get("text") for x in b["content"]["blocks"]]
    assert t == ["párrafo 4", "párrafo 1", "H", "párrafo 3"]
    assert all(x.get("id") for x in b["content"]["blocks"])


def test_sustitucion_entera_de_blocks_conserva_ids_por_alineacion(st):
    a = _with_ids(st, 4)
    ids = _ids(a)
    nb = [dict(b) for b in a["content"]["blocks"]]
    for b in nb:
        b.pop("id")
    nb[1]["text"] = "editado"                                           # editor antiguo: set /blocks sin ids
    nb.insert(0, {"type": "paragraph", "text": "primero"})
    r = st.patch(a["id"], 2, [{"op": "set", "path": "/blocks", "value": nb}])
    rid = _ids(r)
    assert rid[1] == ids[0] and rid[2] == ids[1] and rid[3:] == ids[2:] and rid[0] not in ids


def test_add_sin_id_en_documento_con_ids_recibe_id(st):
    a = _with_ids(st, 3)
    r = st.patch(a["id"], 2, [{"op": "add", "path": "/blocks/-", "value": {"type": "paragraph", "text": "al final"}}])
    assert r["content"]["blocks"][-1]["id"] and len(set(_ids(r))) == 4


def test_exportaciones_ignoran_los_ids(st):
    a = _with_ids(st, 3)
    for fmt in ("md", "html", "json", "docx"):
        data, _m, _n = st.export(a["id"], fmt)
        assert len(data) > 20
    md = st.export(a["id"], "md")[0].decode()
    assert "párrafo 1" in md and _ids(a)[0] not in md


# ── ART2-008 ──
def _sheet(st):
    a = st.create("sheet", "h", {"columns": 3, "rows": [["a", "b", "c"], ["d", "e", "f"], ["g", "h", "i"]]})
    return a


def test_diff_de_revision_celdas_y_deshacer_solo_esas(st):
    a = _sheet(st)
    g = st.patch(a["id"], 1, [{"op": "cell_set", "ref": "A1", "value": "X"}, {"op": "cell_set", "ref": "B2", "value": "Y"}, {"op": "cell_set", "ref": "C3", "value": "Z"}], actor="agent")
    u = st.patch(a["id"], 2, [{"op": "cell_set", "ref": "A3", "value": "mía"}], actor="user")
    d = dr.revision_diff(st, a["id"], 2)
    assert d["actor"] == "agent" and sorted(c["cell"] for c in d["changes"]) == ["A1", "B2", "C3"] and not d["latest"]
    r = dr.undo_revision(st, a["id"], 2)
    rows = r["art"]["content"]["rows"]
    assert rows == [["a", "b", "c"], ["d", "e", "f"], ["mía", "h", "i"]] and r["undone"] == 3 and u["revision"] == 3


def test_deshacer_con_celda_tocada_por_la_persona_es_conflicto(st):
    a = _sheet(st)
    st.patch(a["id"], 1, [{"op": "cell_set", "ref": "A1", "value": "X"}, {"op": "cell_set", "ref": "B2", "value": "Y"}], actor="agent")
    st.patch(a["id"], 2, [{"op": "cell_set", "ref": "B2", "value": "persona"}], actor="user")
    with pytest.raises(dr.UndoConflict) as e:
        dr.undo_revision(st, a["id"], 2)
    assert [c["change"] for c in e.value.conflicts] == ["B2"]
    assert st.get(a["id"])["content"]["rows"][0][0] == "X"               # no se aplicó nada
    r = dr.undo_revision(st, a["id"], 2, partial=True)
    assert r["art"]["content"]["rows"][0][0] == "a" and r["art"]["content"]["rows"][1][1] == "persona" and len(r["skipped"]) == 1


def test_no_se_puede_deshacer_la_creacion_ni_una_revision_sin_cambios(st):
    a = _sheet(st)
    with pytest.raises(ArtifactError):
        dr.undo_revision(st, a["id"], 1)
    b = st.set_title(a["id"], "otro")
    with pytest.raises(ArtifactError, match="nada que deshacer"):
        dr.undo_revision(st, a["id"], b["revision"])


def test_diff_y_deshacer_de_bloques(st):
    a = _with_ids(st, 4)
    ids = _ids(a)
    st.patch(a["id"], 2, [{"op": "block_set", "id": ids[1], "fields": {"text": "nuevo 2"}}, {"op": "block_delete", "id": ids[2]},
                          {"op": "block_insert", "after": ids[3], "block": {"type": "paragraph", "text": "añadido"}}], actor="agent")
    d = dr.revision_diff(st, a["id"], 3)
    assert sorted(c["op"] for c in d["changes"]) == ["add", "remove", "set"] and all(c["unit"] == "block" for c in d["changes"])
    r = dr.undo_revision(st, a["id"], 3)
    assert _texts(r["art"]) == ["párrafo 1", "párrafo 2", "párrafo 3", "párrafo 4"] and _ids(r["art"]) == ids


def test_deshacer_bloque_editado_despues_por_la_persona_es_conflicto(st):
    a = _with_ids(st, 3)
    ids = _ids(a)
    st.patch(a["id"], 2, [{"op": "block_set", "id": ids[0], "fields": {"text": "agente"}}], actor="agent")
    st.patch(a["id"], 3, [{"op": "block_set", "id": ids[0], "fields": {"text": "persona"}}], actor="user")
    with pytest.raises(dr.UndoConflict):
        dr.undo_revision(st, a["id"], 3)


def test_diff_de_diapositivas_por_campo(st):
    a = st.create("slides", "s", {"title": "T", "slides": [{"layout": "title", "title": "Uno"}, {"layout": "bullets", "title": "Dos", "bullets": ["a", "b"]}]})
    st.patch(a["id"], 1, [{"op": "set", "path": "/slides/1/title", "value": "Dos bis"}], actor="agent")
    d = dr.revision_diff(st, a["id"], 2)
    assert [c["path"] for c in d["changes"]] == ["/slides/1/title"]
    assert dr.undo_revision(st, a["id"], 2)["art"]["content"]["slides"][1]["title"] == "Dos"


# ── ART2-009 ──
def test_referencia_estructurada_se_valida_contra_el_contenido(st):
    a = _with_ids(st, 3)
    art = st.get(a["id"])
    ids = _ids(art)
    ok = sel.parse_ref(art, {"kind": "block", "block": ids[1], "start": 0, "end": 4})
    assert ok == {"kind": "block", "block": ids[1], "base_revision": 2, "start": 0, "end": 4}
    for bad in ({"kind": "block", "block": "bnoexiste9"}, {"kind": "block", "block": ids[1], "start": 3, "end": 999}, {"kind": "range", "range": "A1"},
                {"kind": "block", "block": "no un id"}, "texto", {"kind": "block", "block": ids[0], "base_revision": 99}):
        with pytest.raises(ValueError):
            sel.parse_ref(art, bad)


def test_acorta_cambia_solo_ese_bloque_y_lo_de_fuera_pide_confirmar(st):
    a = _with_ids(st, 4)
    art = st.get(a["id"])
    ids = _ids(art)
    ref = sel.parse_ref(art, {"kind": "block", "block": ids[1]})
    assert sel.outside_region(art, ref, [{"op": "block_set", "id": ids[1], "fields": {"text": "corto"}}]) == []
    assert sel.outside_region(art, ref, [{"op": "block_set", "id": ids[2], "fields": {"text": "x"}}]) != []
    assert sel.outside_region(art, ref, [{"op": "block_delete", "id": ids[1]}]) != []             # estructural = fuera


def test_guardia_del_agente_con_seleccion_activa(st):
    a = _with_ids(st, 4)
    ids = _ids(st.get(a["id"]))
    sel.guard_agent_patch(st, a["id"], [{"op": "block_set", "id": ids[2], "fields": {"text": "x"}}])      # sin selección: libre
    sel.set_active(st, a["id"], {"kind": "block", "block": ids[1]}, "párrafo 2")
    sel.guard_agent_patch(st, a["id"], [{"op": "block_set", "id": ids[1], "fields": {"text": "x"}}])
    with pytest.raises(ArtifactError, match="fuera de ella"):
        sel.guard_agent_patch(st, a["id"], [{"op": "block_set", "id": ids[2], "fields": {"text": "x"}}])
    sel.guard_agent_patch(st, a["id"], [{"op": "block_set", "id": ids[2], "fields": {"text": "x"}}], confirmed=True)
    assert "SELECCIÓN" in sel.selection_context(st, a["id"])
    assert sel.get_active(st, a["id"], now=1e12) is None                                                  # caduca


def test_seleccion_de_hoja_y_diapositiva(st):
    h = _sheet(st)
    art = st.get(h["id"])
    ref = sel.parse_ref(art, {"kind": "range", "range": "a1:b2"})
    assert ref["range"] == "A1:B2"
    assert sel.outside_region(art, ref, [{"op": "set", "path": "/rows/1/1", "value": "x"}]) == []
    assert sel.outside_region(art, ref, [{"op": "set", "path": "/rows/2/2", "value": "x"}]) == ["/rows/2/2"]
    with pytest.raises(ValueError):
        sel.parse_ref(art, {"kind": "range", "range": "Z1:Z2"})
    s = st.create("slides", "s", {"title": "T", "slides": [{"layout": "title", "title": "Uno"}, {"layout": "bullets", "title": "Dos", "bullets": ["a"]}]})
    sa = st.get(s["id"])
    r = sel.parse_ref(sa, {"kind": "slide_field", "slide": 1, "field": "title"})
    assert sel.outside_region(sa, r, [{"op": "set", "path": "/slides/1/title", "value": "x"}]) == []
    assert sel.outside_region(sa, r, [{"op": "set", "path": "/slides/0/title", "value": "x"}]) != []
    with pytest.raises(ValueError):
        sel.parse_ref(sa, {"kind": "slide_field", "slide": 9, "field": "title"})


# ── ART2-010 ──
def test_comentario_sin_activar_nunca_llega_al_modelo(st):
    a = _with_ids(st, 3)
    ids = _ids(st.get(a["id"]))
    t = cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "SECRETO-CANARIO no lo leas", author="user")
    assert cm.agent_notes(st, a["id"]) == [] and cm.agent_notes_text(st, a["id"]) == ""
    cm.set_agent(st, a["id"], t["id"], True)
    assert "SECRETO-CANARIO" in cm.agent_notes_text(st, a["id"]) and len(cm.agent_notes(st, a["id"])) == 1
    cm.set_status(st, a["id"], t["id"], "resolved")
    assert cm.agent_notes(st, a["id"]) == [] and "SECRETO" not in cm.agent_notes_text(st, a["id"])
    assert cm.list_threads(st, a["id"], "resolved")[0]["agent"] is False


def test_solo_la_persona_activa_resuelve_o_abre(st):
    a = _with_ids(st, 2)
    ids = _ids(st.get(a["id"]))
    with pytest.raises(ArtifactError):
        cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "x", author="agent")
    t = cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "x")
    for fn in (lambda: cm.set_agent(st, a["id"], t["id"], True, actor="agent"), lambda: cm.set_status(st, a["id"], t["id"], "resolved", actor="agent"),
               lambda: cm.delete_thread(st, a["id"], t["id"], actor="agent"), lambda: cm.reply(st, a["id"], t["id"], "yo respondo", author="agent")):
        with pytest.raises(ArtifactError):
            fn()
    cm.set_agent(st, a["id"], t["id"], True)
    assert cm.reply(st, a["id"], t["id"], "hecho", author="agent")["messages"][-1]["author"] == "agent"
    with pytest.raises(ArtifactError):
        cm.reply(st, a["id"], "zzzzzzzz", "x")


def test_comentarios_no_suben_revision_ni_se_exportan(st):
    a = _with_ids(st, 2)
    ids = _ids(st.get(a["id"]))
    rev = st.get(a["id"])["revision"]
    cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "CANARIO-COMENTARIO")
    assert st.get(a["id"])["revision"] == rev and len(st.history(a["id"])) == rev
    for fmt in ("md", "html", "json", "docx"):
        assert b"CANARIO-COMENTARIO" not in st.export(a["id"], fmt)[0]
    assert "CANARIO-COMENTARIO" not in json.dumps(st.get(a["id"])) + json.dumps(st.history(a["id"]))


def test_ancla_huerfana_y_validacion_del_ancla(st):
    a = _with_ids(st, 3)
    ids = _ids(st.get(a["id"]))
    with pytest.raises(ArtifactError):
        cm.create_thread(st, a["id"], {"kind": "block", "block": "bnoexiste9"}, "x")
    cm.create_thread(st, a["id"], {"kind": "block", "block": ids[1]}, "x")
    assert cm.list_threads(st, a["id"])[0]["orphan"] is False
    st.patch(a["id"], 2, [{"op": "block_delete", "id": ids[1]}])
    assert cm.list_threads(st, a["id"])[0]["orphan"] is True


def test_limites_de_comentarios(st):
    a = _with_ids(st, 2)
    ids = _ids(st.get(a["id"]))
    with pytest.raises(ArtifactError):
        cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "   ")
    t = cm.create_thread(st, a["id"], {"kind": "block", "block": ids[0]}, "z" * 10000)
    assert len(t["messages"][0]["text"]) == cm.MAX_TEXT


# ── rutas ──
@pytest.fixture
def client(st, monkeypatch):
    monkeypatch.setattr(ac, "store", lambda: st)
    app = FastAPI()
    app.include_router(ac.router)
    return TestClient(app)


def test_rutas_bloques_conflicto_diff_y_deshacer(st, client):
    a = st.create("docs", "d", _doc(5))
    r = client.post(f"/api/art/{a['id']}/blocks/ensure-ids")
    assert r.status_code == 200 and r.json()["revision"] == 2
    assert client.post(f"/api/art/{a['id']}/blocks/ensure-ids").json()["revision"] == 2                    # idempotente
    ids = _ids(r.json())
    ok = client.post(f"/api/art/{a['id']}/blocks", json={"base_revision": 2, "ops": [{"op": "block_set", "id": ids[2], "fields": {"text": "u"}}], "actor": "user"})
    assert ok.status_code == 200
    ok2 = client.post(f"/api/art/{a['id']}/blocks", json={"base_revision": 2, "ops": [{"op": "block_set", "id": ids[4], "fields": {"text": "g"}}], "actor": "agent"})
    assert ok2.status_code == 200 and _texts(ok2.json())[2:5] == ["u", "párrafo 4", "g"]
    c = client.post(f"/api/art/{a['id']}/blocks", json={"base_revision": 2, "ops": [{"op": "block_set", "id": ids[2], "fields": {"text": "otro"}}], "actor": "agent"})
    assert c.status_code == 409 and c.json()["paths"] == [f"/blocks/{ids[2]}"]
    d = client.get(f"/api/art/{a['id']}/revisions/4/diff").json()
    assert d["actor"] == "agent" and d["latest"] and len(d["changes"]) == 1
    u = client.post(f"/api/art/{a['id']}/revisions/4/undo", json={})
    assert u.status_code == 200 and _texts(u.json())[4] == "párrafo 5" and _texts(u.json())[2] == "u"
    assert client.get(f"/api/art/{a['id']}/revision").json()["revision"] == 5
    assert client.post(f"/api/art/{a['id']}/blocks", json={"base_revision": 99, "ops": [{"op": "block_delete", "id": ids[0]}]}).status_code == 400
    assert client.get("/api/art/aaaaaaaaaaaa/revision").status_code == 404


def test_rutas_targeted_y_comentarios(st, client):
    a = st.create("docs", "d", _doc(4))
    ids = _ids(client.post(f"/api/art/{a['id']}/blocks/ensure-ids").json())
    ref = {"kind": "block", "block": ids[1], "base_revision": 2}
    r = client.post(f"/api/art/{a['id']}/targeted", json={"ref": ref, "ops": [{"op": "block_set", "id": ids[1], "fields": {"text": "corto"}}]})
    assert r.status_code == 200 and _texts(r.json()) == ["párrafo 1", "corto", "párrafo 3", "párrafo 4"]
    fuera = client.post(f"/api/art/{a['id']}/targeted", json={"ref": {**ref, "base_revision": 3}, "ops": [{"op": "block_set", "id": ids[3], "fields": {"text": "x"}}]})
    assert fuera.status_code == 422 and fuera.json()["needs_confirmation"] is True
    conf = client.post(f"/api/art/{a['id']}/targeted", json={"ref": {**ref, "base_revision": 3}, "confirm": True, "ops": [{"op": "block_set", "id": ids[3], "fields": {"text": "x"}}]})
    assert conf.status_code == 200
    cambio = client.post(f"/api/art/{a['id']}/targeted", json={"ref": ref, "ops": [{"op": "block_set", "id": ids[1], "fields": {"text": "otra vez"}}]})
    assert cambio.status_code == 409 and cambio.json()["conflict"] == "region"
    t = client.post(f"/api/art/{a['id']}/comments", json={"anchor": {"kind": "block", "block": ids[0]}, "text": "nota"}).json()
    assert client.get(f"/api/art/{a['id']}/comments/agent").json()["notes"] == []
    assert client.post(f"/api/art/{a['id']}/comments/{t['id']}/agent", json={"on": True}).json()["agent"] is True
    assert len(client.get(f"/api/art/{a['id']}/comments/agent").json()["notes"]) == 1
    assert client.post(f"/api/art/{a['id']}/comments/{t['id']}/status", json={"status": "resolved"}).json()["status"] == "resolved"
    assert client.get(f"/api/art/{a['id']}/comments/agent").json()["notes"] == []
    assert client.post(f"/api/art/{a['id']}/comments/{t['id']}/nada", json={}).status_code == 404
