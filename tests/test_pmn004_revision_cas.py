"""PMN-004 — Revisión concurrente: CAS completo y rechazo que no renazca.

Caracteriza ReviewStore/apply (memory/review.py) y fija: (1) aplicar compara el texto COMPLETO (la vista previa de 500 caracteres
no es el CAS); (2) lo rechazado no renace tras la poda por MAX_ITEMS ni tras reiniciar; (3) store/scope distintos no colisionan;
(4) la configuración se valida también al CARGAR; (5) dos aplicaciones concurrentes crean a lo sumo un derivado.
"""
import asyncio
import json
import threading

import pytest

from app.memory import blocks as mb, review as rv, store as S


def _store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    return s


def _add(s, t):
    return asyncio.run(s.add_fact(t, decide=False))


def _prop(ref, before, after, **kw):
    return {"ref_id": ref, "before": before, "after": after, "kind": "user", "reason": "x", **kw}


def test_texto_largo_se_aplica_con_el_texto_completo(tmp_path):
    s = _store(tmp_path)
    largo = "Vive en Madrid " + "y trabaja mucho " * 60          # > 500 caracteres
    nuevo = "Vive en Girona " + "y descansa bien " * 60
    viejo = _add(s, largo)
    largo = next(b.value for b in mb.list_blocks(s) if b.id == viejo)        # el almacén ya normaliza/acota el texto
    assert len(largo) > 500
    nuevo = nuevo[:len(largo)]
    st = rv.ReviewStore(tmp_path / "datos")
    p = st.add_many([_prop(viejo, largo, nuevo)], store_key="k")[0]
    assert len(p["before"]) <= 500 and len(p["after"]) <= 500          # la vista previa sigue acotada (API compatible)
    res = rv.apply(s, st, p["id"])
    assert res["status"] == "applied", res["status"]
    vivos = {b.value for b in mb.list_blocks(s)}
    assert nuevo in vivos and largo not in vivos                       # no se guardó el «después» truncado
    s.close()


def test_editar_antes_de_aprobar_no_resucita(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    st = rv.ReviewStore(tmp_path / "datos")
    p = st.add_many([_prop(viejo, "Vive en Madrid", "Vive en Sevilla")], store_key="k")[0]
    mb.update_block(s, viejo, value="Vive en Lugo", by="user")
    assert rv.apply(s, st, p["id"])["status"] == "obsolete"
    vivos = {b.value for b in mb.list_blocks(s)}
    assert vivos == {"Vive en Lugo"}
    s.close()


def test_rechazo_no_renace_tras_la_poda_ni_reinicio(tmp_path):
    d = tmp_path / "datos"
    st = rv.ReviewStore(d)
    primera = _prop("ref-0", "a0", "b0")
    p = st.add_many([primera], store_key="k")[0]
    st.set_status(p["id"], "rejected")
    # >MAX_ITEMS propuestas posteriores: la poda borra lo resuelto más antiguo
    st.add_many([_prop(f"ref-{i}", f"a{i}", f"b{i}") for i in range(1, rv.MAX_ITEMS + 60)], store_key="k")
    for it in st.list():
        if it["status"] == "proposed":
            st.set_status(it["id"], "rejected")
    st.add_many([_prop(f"z{i}", "q", f"w{i}") for i in range(10)], store_key="k")      # fuerza otro guardado/poda
    assert len(st.list()) <= rv.MAX_ITEMS
    st2 = rv.ReviewStore(d)                                            # «reinicio»
    assert st2.add_many([primera], store_key="k") == []                 # lo rechazado no vuelve a proponerse


def test_mismo_ref_en_otro_scope_no_colisiona(tmp_path):
    st = rv.ReviewStore(tmp_path / "datos")
    a = st.add_many([_prop("r1", "antes", "despues", scope="global")], store_key="storeA")
    c = st.add_many([_prop("r1", "antes", "despues", scope="project:p1")], store_key="storeA")
    assert len(a) == 1 and len(c) == 1 and a[0]["id"] != c[0]["id"]
    assert st.add_many([_prop("r1", "antes", "despues", scope="global")], store_key="storeA") == []   # misma identidad: dedupe
    # el store no entra en la identidad (lo distingue el uuid de ref_id; test_new11 exige dedupe con otra etiqueta de store)
    assert st.add_many([_prop("r1", "antes", "despues", scope="global")], store_key="storeB") == []


def test_config_corrupta_en_disco_se_valida_al_cargar(tmp_path):
    d = tmp_path / "datos"
    d.mkdir()
    (d / rv.CONFIG_FILE).write_text(json.dumps({"enabled": "no", "every_h": 0, "notify": 1}), encoding="utf-8")
    cfg = rv.load_config(d)
    assert cfg == rv.DEFAULTS
    (d / rv.CONFIG_FILE).write_text(json.dumps({"enabled": False, "every_h": 99999}), encoding="utf-8")
    cfg = rv.load_config(d)
    assert cfg["enabled"] is False and cfg["every_h"] == rv.DEFAULTS["every_h"]


def test_dos_applies_concurrentes_crean_un_solo_derivado(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    st = rv.ReviewStore(tmp_path / "datos")
    p = st.add_many([_prop(viejo, "Vive en Madrid", "Vive en Sevilla")], store_key="k")[0]
    out = []
    hs = [threading.Thread(target=lambda: out.append(rv.apply(s, rv.ReviewStore(tmp_path / "datos"), p["id"])["status"]))
          for _ in range(4)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    assert set(out) == {"applied"}
    assert sum(1 for b in mb.list_blocks(s) if b.value == "Vive en Sevilla") == 1
    s.close()


def test_propuesta_legada_sin_campos_nuevos_sigue_aplicando(tmp_path):
    """Datos existentes (antes de PMN-004) no tienen before_full/after_full: se aplican con before/after como hasta ahora."""
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    d = tmp_path / "datos"
    d.mkdir()
    k = rv._key(viejo, "Vive en Madrid", "Vive en Sevilla")
    legado = {"items": [{"id": "rv_" + k[:12], "key": k, "ref_id": viejo, "before": "Vive en Madrid", "after": "Vive en Sevilla",
                         "kind": "user", "reason": "x", "scope": "global", "store": "k", "created": 1.0, "status": "proposed",
                         "mem_id": None}], "seen": 0}
    (d / rv.FILE).write_text(json.dumps(legado), encoding="utf-8")
    st = rv.ReviewStore(d)
    assert rv.apply(s, st, "rv_" + k[:12])["status"] == "applied"
    s.close()
