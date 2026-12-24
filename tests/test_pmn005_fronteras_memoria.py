"""PMN-005 — Fronteras de memoria de cuenta (global), proyecto y chat, decididas en el SERVIDOR.

Caracteriza la visibilidad actual (A no sale en B; el chat global no ve lo del proyecto; el proyecto ve lo global) y fija:
control revocable «leer memoria global en este proyecto», promoción proyecto→global solo con confirmación y procedencia, y que
nada de esto concede permisos (es memoria).
"""
import asyncio
import json

import pytest

from app.memory import blocks as mb, scope_policy as sp, store as S

PA, PB = "proyecto-aaa1", "proyecto-bbb2"


def _store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    return s


def _add(s, t, scope=None):
    return asyncio.run(s.add_fact(t, decide=False, scope=scope))


def _ve(s, q, scope):
    rr = asyncio.run(s.search_status(q, k=5, scope=scope))
    return [r["content"] for r in rr]


def test_caracteriza_visibilidad_actual(tmp_path):
    s = _store(tmp_path)
    _add(s, "canario zafiro uno del proyecto A", f"project:{PA}")
    _add(s, "canario global esmeralda dos")
    assert any("zafiro" in c for c in _ve(s, "canario zafiro", f"project:{PA}"))
    assert not any("zafiro" in c for c in _ve(s, "canario zafiro", f"project:{PB}"))          # A no sale en B
    assert not any("zafiro" in c for c in _ve(s, "canario zafiro", None))                       # el chat global no ve el proyecto
    assert any("esmeralda" in c for c in _ve(s, "canario esmeralda", f"project:{PA}"))          # el proyecto ve lo global (hoy)
    s.close()


def test_politica_por_defecto_conserva_el_comportamiento(tmp_path):
    assert sp.get(tmp_path, PA) == {"read_global": True}
    assert sp.scope_for(tmp_path, PA) == f"project:{PA}"
    assert sp.scope_for(tmp_path, None) is None
    assert sp.scope_for(tmp_path, "../../etc") is None                       # id falsificado: ni lee ni crea nada


def test_apagar_el_vinculo_excluye_lo_global_y_es_revocable(tmp_path):
    s = _store(tmp_path)
    _add(s, "canario global esmeralda dos")
    _add(s, "canario zafiro del proyecto A", f"project:{PA}")
    assert sp.set_read_global(tmp_path, PA, False) == {"read_global": False}
    sc = sp.scope_for(tmp_path, PA)
    assert sc == f"only:project:{PA}"
    assert not any("esmeralda" in c for c in _ve(s, "canario esmeralda", sc))
    assert any("zafiro" in c for c in _ve(s, "canario zafiro", sc))
    # el índice (caché) tampoco lo cuela
    from app.memory import recall
    assert not any("esmeralda" in str(x) for x in recall.indice(s, sc))
    sp.set_read_global(tmp_path, PA, True)
    assert any("esmeralda" in c for c in _ve(s, "canario esmeralda", sp.scope_for(tmp_path, PA)))
    assert sp.get(tmp_path, PB) == {"read_global": True}                      # otro proyecto no se ve afectado
    s.close()


def test_politica_valida_entrada_y_archivo_corrupto(tmp_path):
    with pytest.raises(ValueError):
        sp.set_read_global(tmp_path, PA, "no")
    with pytest.raises(ValueError):
        sp.set_read_global(tmp_path, "x/../y", True)
    (tmp_path / sp.FILE).write_text("{no es json", encoding="utf-8")
    assert sp.get(tmp_path, PA) == {"read_global": True}
    (tmp_path / sp.FILE).write_text(json.dumps({PA: {"read_global": "false"}, "otro": 3}), encoding="utf-8")
    assert sp.get(tmp_path, PA) == {"read_global": True}                       # valor no booleano en disco: se ignora


def test_promover_exige_confirmacion_y_conserva_procedencia(tmp_path):
    s = _store(tmp_path)
    bid = _add(s, "canario zafiro del proyecto A", f"project:{PA}")
    pre = sp.promote_preview(s, bid)
    assert pre["from_scope"] == f"project:{PA}" and pre["text"] == "canario zafiro del proyecto A" and pre["already_promoted"] is None
    with pytest.raises(PermissionError):
        sp.promote(s, bid, confirm=False)
    assert not any("zafiro" in c for c in _ve(s, "canario zafiro", f"project:{PB}"))          # nada se copió sin confirmar
    nid = sp.promote(s, bid, confirm=True)
    assert nid and nid != bid
    assert any("zafiro" in c for c in _ve(s, "canario zafiro", f"project:{PB}"))             # ahora es global
    vivos = {b.id: b for b in mb.list_blocks(s)}
    assert vivos[bid].scope == f"project:{PA}" and vivos[nid].scope == "global"                 # el original no se mueve
    assert sp.promote(s, bid, confirm=True) == nid                                         # idempotente
    assert sp.promote_preview(s, bid)["already_promoted"] == nid
    s.close()


def test_solo_se_promueve_lo_de_un_proyecto(tmp_path):
    s = _store(tmp_path)
    g = _add(s, "dato global ya existente")
    with pytest.raises(ValueError):
        sp.promote_preview(s, g)
    with pytest.raises(KeyError):
        sp.promote_preview(s, "no-existe")
    s.close()


def test_borrar_proyecto_no_toca_lo_global_ajeno(tmp_path):
    s = _store(tmp_path)
    _add(s, "global ajeno esmeralda")
    _add(s, "solo del proyecto A zafiro", f"project:{PA}")
    assert s.purge_scope_sync(f"project:{PA}") == 1
    assert any("esmeralda" in c for c in _ve(s, "global esmeralda", None))
    assert not any("zafiro" in c for c in _ve(s, "zafiro", f"project:{PA}"))
    s.close()


def test_el_ambito_del_chat_y_de_las_herramientas_sale_de_la_politica(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.core import prompt_builder as pb

    class Req:
        project_id = PA
    assert pb.memory_scope(Req()) == f"project:{PA}"
    sp.set_read_global(tmp_path / "datos", PA, False)
    assert pb.memory_scope(Req()) == f"only:project:{PA}"
    Req.project_id = None
    assert pb.memory_scope(Req()) is None


class _Perfil:
    def __init__(self):
        self.hechos = {}

    def upsert_fact(self, k, v):
        self.hechos[k] = v


def test_la_captura_automatica_de_un_chat_de_proyecto_no_se_filtra_a_global_ni_a_otros(tmp_path):
    from types import SimpleNamespace
    from app.memory import turn
    s = _store(tmp_path)
    st = SimpleNamespace(memory_profile=_Perfil(), memory_store=s)
    cfg = SimpleNamespace(memory_db_path=str(tmp_path / "m.db"))
    # sin proyecto: sigue yendo a lo global (comportamiento histórico, caracterizado)
    asyncio.run(turn.extract_after_turn(st, cfg, "Me encanta el café de especialidad"))
    assert any("café" in c for c in _ve(s, "café especialidad", None))
    assert st.memory_profile.hechos
    # chat de proyecto A: el recuerdo queda en el ámbito de A; no toca el perfil global
    st2 = SimpleNamespace(memory_profile=_Perfil(), memory_store=s)
    asyncio.run(turn.extract_after_turn(st2, cfg, "Me gusta el proyecto secreto zafiro", project_id=PA))
    assert any("zafiro" in c for c in _ve(s, "proyecto secreto zafiro", f"project:{PA}"))
    assert not any("zafiro" in c for c in _ve(s, "proyecto secreto zafiro", f"project:{PB}"))
    assert not any("zafiro" in c for c in _ve(s, "proyecto secreto zafiro", None))
    assert st2.memory_profile.hechos == {}
    s.close()
