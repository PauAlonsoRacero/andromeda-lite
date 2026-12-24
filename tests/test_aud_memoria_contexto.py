"""Auditoría de memoria/RAG/contexto (30-nov): cada defecto reproducido con un banco simulado determinista (sin modelos).

AUD-MEM-01 «Cambié a …» (con tilde) no sustituía el dato viejo · AUD-MEM-02 un chat de proyecto no recuperaba su memoria ·
AUD-MEM-03 «olvida que…» borraba de más y dejaba lo sustituido · AUD-MEM-04 la memoria de un proyecto entraba en todos los chats ·
AUD-MEM-05 editar un bloque dejaba el vector del texto viejo · AUD-CTX-06 órdenes/decisiones en catalán se perdían al compactar ·
AUD-CTX-07 el recorte se llevaba la petición real en modo structured/text · AUD-MEM-08 la fecha no llegaba si el dato estaba en el
perfil · AUD-MEM-09 fechas concretas («el 12 de octubre») · AUD-MEM-10 recuerdo trampa por «se llama» · AUD-MEM-11 la instrucción
larga se comía la memoria con num_ctx 4096.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
T0 = 1_760_000_000


def _run(c):
    return asyncio.run(c)


def _iso(d):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 + d * 86400))


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "0")
    from app.memory.store import SemanticMemoryStore
    s = SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vectores(texts, kind="document"):
        return [None] * len(texts)
    s.embed.embed_batch = sin_vectores
    yield s
    s.close()


def _vigentes(s):
    return [r["content"] for r in _run(s.list_all())]


def _todos(s):
    return [r["content"] for r in _run(s.list_all(limit=100_000, include_superseded=True))]


def _prompt(s, q, prof=None, scope=None, num_ctx=8192):
    from app.core import prompt_builder as pb
    parts = pb.PromptParts(message=q)
    _run(pb.add_memory_async(parts, q, prof, s, incognito=False, scope=scope))
    parts.meta["num_ctx"] = num_ctx
    return parts.render()


# ── AUD-MEM-01 ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viejo,nuevo", [("Uso Windows 10 en mi portátil", "Cambié a Linux Ubuntu en mi portátil"),
                                         ("Trabajo con Java en el backend", "Me he pasado a Kotlin en el backend"),
                                         ("Faig servir Firefox al portàtil", "Ja no faig servir Firefox al portàtil, ara Chrome")])
def test_cambio_con_tilde_o_en_catalan_sustituye_al_dato_viejo(store, viejo, nuevo):
    _run(store.add_fact(viejo, created_at=_iso(1)))
    _run(store.add_fact(nuevo, created_at=_iso(30)))
    assert viejo not in _vigentes(store) and viejo in _todos(store)     # sustituido, no borrado (queda en el histórico)


# ── AUD-MEM-03 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_olvidar_no_borra_otros_gustos_ni_deja_lo_sustituido(store):
    from app.core import prompt_builder as pb
    for i, t in enumerate(["Me gusta el color azul", "Me gusta el Audi TT", "Mi color favorito antes era el rojo", "Vivo en Lyon"]):
        _run(store.add_fact(t, created_at=_iso(i)))
    _run(store.add_fact("Ya no vivo en Lyon, ahora vivo en Bolonia", created_at=_iso(10)))
    _run(pb.handle_memory_commands(pb.PromptParts(), "olvida que me gusta el color azul", None, store, False))
    quedan = _todos(store)
    assert "Me gusta el color azul" not in quedan
    assert "Me gusta el Audi TT" in quedan and "Mi color favorito antes era el rojo" in quedan     # antes: borrados
    _run(pb.handle_memory_commands(pb.PromptParts(), "olvida que vivía en Lyon", None, store, False))
    assert not any("Lyon" in t for t in _todos(store))                 # antes: «Vivo en Lyon» (sustituido) sobrevivía
    assert "Lyon" not in _prompt(store, "¿Dónde vivía antes?")


def test_olvidar_en_el_perfil_no_arrastra_datos_que_solo_comparten_una_palabra(tmp_path):
    from app.memory.profile import MemoryProfile
    p = MemoryProfile(tmp_path / "p.json")
    p.upsert_fact("gustos:azul", "Me gusta el color azul")
    p.upsert_fact("gustos:rojo", "Mi color favorito para la ropa es el rojo")
    assert p.forget_matching("me gusta el color azul") == ["Me gusta el color azul"]
    assert p.forget_matching("el rojo") == ["Mi color favorito para la ropa es el rojo"]


def test_olvidar_con_muchos_recuerdos_mira_todos(store):
    from app.core import prompt_builder as pb
    _run(store.add_fact("Mi gato se llama Pixel", created_at=_iso(0)))
    for i in range(205):
        _run(store.add_fact(f"Dato de relleno número {i} sobre tema{i}", created_at=_iso(1 + i), decide=False))
    _run(pb.handle_memory_commands(pb.PromptParts(), "olvida que mi gato se llama Pixel", None, store, False))
    assert "Mi gato se llama Pixel" not in _todos(store)               # antes: list_all() solo miraba los 200 más recientes


# ── AUD-MEM-02 / 04 ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_memoria_de_proyecto_no_fuga_y_si_llega_a_su_proyecto(store):
    from app.core import prompt_builder as pb
    _run(store.add_fact("El cliente del proyecto usa la base Oracle7", scope="project:p1", decide=False))
    _run(store.add_fact("Mi editor es Zed", created_at=_iso(1)))
    assert "Oracle7" not in _prompt(store, "¿Qué base de datos uso?")                     # chat global
    assert "Oracle7" not in _prompt(store, "¿Qué base de datos uso?", scope="project:p2")  # otro proyecto
    assert "Oracle7" in _prompt(store, "¿Qué base usa el cliente?", scope="project:p1")
    assert "Mi editor es Zed" in _prompt(store, "¿Qué editor uso?", scope="project:p1")     # lo global sigue visible

    class Req:
        project_id = "p1"
    assert pb.memory_scope(Req()) == "project:p1"
    Req.project_id = None
    assert pb.memory_scope(Req()) is None


# ── AUD-MEM-05 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_editar_un_bloque_invalida_su_vector(store):
    from app.memory import blocks as mb
    from app.memory import embeddings as emb
    mid = _run(store.add_fact("Vivo en Lyon", created_at=_iso(1)))
    with store._lock:
        c = store._db()
        c.execute("UPDATE memories SET vec=?, vec_scheme=? WHERE id=?", (emb.pack([1.0, 0.0]), "x", mid))
        c.commit()
    mb.update_block(store, mid, value="Vivo en Bolonia")
    with store._lock:
        fila = store._db().execute("SELECT vec, vec_scheme FROM memories WHERE id=?", (mid,)).fetchone()
    assert fila["vec"] is None and fila["vec_scheme"] is None          # queda pendiente de reindexar (stale_count)


# ── AUD-MEM-08 ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("q", ["¿Cuándo te dije que vivo en Bolonia?", "Quan et vaig dir on visc?", "When did I tell you I live in Bolonia?"])
def test_la_fecha_llega_aunque_el_dato_este_en_el_perfil(store, tmp_path, q):
    from app.memory.profile import MemoryProfile
    prof = MemoryProfile(tmp_path / "p.json")
    prof.upsert_fact("ubicacion", "Vivo en Bolonia")
    _run(store.add_fact("Vivo en Bolonia", created_at=_iso(5)))
    assert f"[{_iso(5)[:10]}] Vivo en Bolonia" in _prompt(store, q, prof=prof)


def test_sin_pregunta_de_fecha_no_se_duplica_el_dato_del_perfil(store, tmp_path):
    from app.memory.profile import MemoryProfile
    prof = MemoryProfile(tmp_path / "p.json")
    prof.upsert_fact("ubicacion", "Vivo en Bolonia")
    _run(store.add_fact("Vivo en Bolonia", created_at=_iso(5)))
    assert _prompt(store, "¿Dónde vivo?", prof=prof).count("Vivo en Bolonia") == 1


# ── AUD-MEM-09 ────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("q,dia", [("¿Qué te conté el 12 de octubre?", "2026-10-12"), ("Què et vaig dir el 3 de març?", "2026-03-03"),
                                   ("What did I say on October 12?", "2026-10-12"), ("¿qué pasó el 2026-10-05?", "2026-10-05")])
def test_fechas_concretas_acotan_el_dia(q, dia):
    from app.memory import ranking as rk
    ahora = float(time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, 0)))
    r = rk.time_range(q, ahora)
    assert r is not None and time.strftime("%Y-%m-%d", time.gmtime(r.start)) == dia and r.end - r.start == 86400
    assert rk.time_range("el 31 de febrero", ahora) is None and rk.time_range("tengo 3 gatos", ahora) is None


def test_pregunta_por_fecha_concreta_encuentra_lo_dicho_ese_dia(store):
    _run(store.add_fact("Empecé el curso de Rust", created_at="2026-10-12T10:00:00Z"))
    _run(store.add_fact("Compré una bici", created_at="2026-09-01T10:00:00Z"))
    res = _run(store.search("¿Qué te conté el 12 de octubre?", k=3, now=float(time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, 0)))))
    assert res and res[0]["content"] == "Empecé el curso de Rust"


# ── AUD-MEM-10 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_recuerdo_trampa_por_predicado_comun_no_entra(store):
    _run(store.add_fact("Mi perro se llama Luna", created_at=_iso(1)))
    assert not _run(store.search("¿Cómo se llama mi gato?", k=8))
    assert "Luna" not in _prompt(store, "¿Cómo se llama mi gato?")
    assert "Luna" in _prompt(store, "¿Cómo se llama mi perro?")
    _run(store.add_fact("Me llamo Pau", created_at=_iso(2)))
    assert any("Pau" in r["content"] for r in _run(store.search("¿Cómo me llamo?", k=8)))   # solo predicado: cuenta


# ── banco P40 por el camino de producción (perfil vacío, vectores hash) ───────────────────────────────────────────────
def test_banco_p40_produccion_por_categoria():
    sys.path.insert(0, str(RAIZ))
    import tempfile

    from app.core import prompt_builder as pb
    from eval import memory_eval as ME

    async def medir():
        por: dict[tuple[int, str], list[bool]] = {}
        with tempfile.TemporaryDirectory() as td:
            for c in ME.load_set():
                s = await ME._store(Path(td), c)
                try:
                    for n in (4096, 8192):
                        parts = pb.PromptParts(message=c["q"])
                        await pb.add_memory_async(parts, c["q"], None, s, incognito=False)
                        parts.meta["num_ctx"] = n
                        por.setdefault((n, c["cat"]), []).append(ME.correcto(c, ME.sim_reader(c, parts.render())))
                finally:
                    s.close()
        return {k: sum(v) / len(v) for k, v in por.items()}
    r = _run(medir())
    # antes (30-nov): 4096 → multisalto 0,54 · temporal 0,81 · sin_recuerdo 0,12 ; 8192 → sin_recuerdo 0,00
    assert r[(4096, "multisalto")] >= 0.9 and r[(4096, "temporal")] >= 0.95 and r[(4096, "monosalto")] >= 0.95, r
    assert r[(4096, "sin_recuerdo")] >= 0.9 and r[(8192, "sin_recuerdo")] >= 0.9, r
    assert all(r[(8192, c)] >= 0.95 for c in ("monosalto", "multisalto", "temporal", "dominio_abierto")), r


# ── AUD-CTX-06 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_compactar_conserva_ordenes_decisiones_y_restricciones_en_catalan():
    from app.context import canaries as cn
    from app.context.compact import compact_messages
    msgs = [{"role": "system", "content": "sistema"},
            {"role": "user", "content": "A partir d'ara respon sempre en català."},
            {"role": "assistant", "content": "D'acord."},
            {"role": "user", "content": "Hem decidit fer servir PostgreSQL per a la base de dades."},
            {"role": "user", "content": "No toquis el fitxer config.py."},
            {"role": "user", "content": "No toques el archivo .env."}]
    msgs += [{"role": "user" if i % 2 else "assistant", "content": f"missatge de farciment {i} " * 30} for i in range(12)]
    tipos = {c.kind for c in cn.extract(msgs[1:6])}
    assert {"rule", "decision", "constraint"} <= tipos
    out, info = _run(compact_messages(msgs, store=None, conv="c", keep_recent=4))
    texto = out[1]["content"]
    assert info["compacted"]
    for frase in ("A partir d'ara respon sempre en català.", "Hem decidit fer servir PostgreSQL", "No toquis el fitxer config.py.",
                  "No toques el archivo .env."):
        assert frase in texto, frase


# ── AUD-CTX-07 ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_recortar_historial_conserva_la_peticion_real_en_modo_structured():
    from app.context.layers import trim_history
    est = lambda s: len(s) // 4 + 1                                        # noqa: E731
    pide = {"role": "user", "content": "Arregla el test de login sin tocar la base de datos"}
    msgs = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "hola"}, pide]
    for i in range(6):
        msgs += [{"role": "assistant", "content": f'{{"tool": "read_file", "n": {i}}}'},
                 {"role": "user", "content": "Resultados de las herramientas:\n[read_file]\n" + "x" * 400}]
    out = trim_history(msgs, 300, est)
    assert out[0] == pide                                                 # antes: la petición se descartaba
    assert out[-1] == msgs[-1] and len(out) < len(msgs)
    assert sum(est(m["content"]) + 4 for m in out) <= 300 + est(pide["content"]) + 4


def test_recortar_historial_en_modo_nativo_no_cambia():
    from app.context.layers import trim_history
    est = lambda s: len(s) // 4 + 1                                        # noqa: E731
    msgs = [{"role": "user", "content": "a" * 400}, {"role": "assistant", "content": "b" * 400},
            {"role": "user", "content": "pregunta final"}]
    assert trim_history(msgs, 50, est) == msgs[2:]
