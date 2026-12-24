"""PERF-ARCH 2 (1-dic): memoizaciones e índices de la auditoría de rendimiento. Cada una conserva el resultado del cálculo directo."""
import os
import sqlite3
import time
from pathlib import Path
import app.core.volume_probe as vp

from app import plugins as pl
from app.context import meter
from app.core import version_store as vs
from app.platform_support import language
from app.memory.store import SemanticMemoryStore
from app.skills.loader import SkillRegistry

REPO = Path(__file__).resolve().parents[1]


# ── detect_lang memoizada ───────────────────────────────────────────────────────────────────────────────────────────
def test_detect_lang_memoizada_igual_que_directa():
    textos = ["", "hola, ¿qué tal? el perro de la casa", "the quick brown fox jumps over the lazy dog", "a" * 5000,
              "el la los las que de un una por para con es en " * 200]
    language._LANG_CACHE.clear()
    for t in textos * 2:
        assert meter.detect_lang(t) == language._detect_lang(t)


def test_detect_lang_cache_acotada_y_sin_textos_enormes():
    language._LANG_CACHE.clear()
    meter.detect_lang("x" * (language._LANG_CACHE_MAX_LEN + 1))
    assert all(isinstance(k, tuple) and len(repr(k)) < 60 for k in language._LANG_CACHE)      # un prompt enorme no se retiene: solo su huella
    for i in range(language._LANG_CACHE_MAX + 10):
        meter.detect_lang(f"mensaje {i}")
    assert len(language._LANG_CACHE) <= language._LANG_CACHE_MAX


def test_estimate_no_cambia():
    m = meter.ContextMeter.__new__(meter.ContextMeter)
    m._ratios, m._model_ratios = {}, {}
    assert m.estimate("hola " * 100) == m.estimate("hola " * 100, lang=language._detect_lang("hola " * 100))


# ── registro de skills: una construcción, mismo catálogo ────────────────────────────────────────────────────────────
def test_skill_registry_extra_dirs_equivale_a_set_extra_dirs(tmp_path):
    extra = pl.enabled_skill_dirs(REPO / "config" / "plugins", tmp_path)
    a = SkillRegistry(REPO / "config" / "skills", user_skills_dir=tmp_path / "u")
    a.set_extra_dirs(extra)
    b = SkillRegistry(REPO / "config" / "skills", user_skills_dir=tmp_path / "u", extra_dirs=extra)
    assert sorted(a.skills) == sorted(b.skills) and a.extra_dirs == b.extra_dirs
    assert [e["file"] if isinstance(e, dict) and "file" in e else str(e) for e in a.load_errors] == \
           [e["file"] if isinstance(e, dict) and "file" in e else str(e) for e in b.load_errors]


# ── memories(root_id) ───────────────────────────────────────────────────────────────────────────────────────────────
def test_indice_root_id_se_crea_sin_tocar_user_version(tmp_path):
    db = tmp_path / "m.db"
    SemanticMemoryStore(str(db))
    c = sqlite3.connect(db)  # open_db-ok
    try:
        assert any(r[1] == "idx_memories_root" for r in c.execute("PRAGMA index_list(memories)"))
        v = c.execute("PRAGMA user_version").fetchone()[0]
        plan = " ".join(str(r) for r in c.execute("EXPLAIN QUERY PLAN SELECT content FROM memories WHERE root_id=? AND id<>?", ("a", "b")))
    finally:
        c.close()
    assert "idx_memories_root" in plan
    assert v == 4                                                    # el índice no es una migración
    SemanticMemoryStore(str(db))                                     # reabrir es idempotente


# ── sondeo del volumen ──────────────────────────────────────────────────────────────────────────────────────────────
def test_sondeo_de_volumen_una_vez_por_dispositivo(tmp_path, monkeypatch):
    llamadas = []
    monkeypatch.setattr(vp, "_probe_volume_uncached", lambda r: llamadas.append(r) or (False, True))
    vp._PROBE_CACHE.clear()
    assert vp._probe_volume(tmp_path) == (False, True)
    (tmp_path / "otra").mkdir()
    assert vp._probe_volume(tmp_path / "otra") == (False, True)      # mismo st_dev
    assert len(llamadas) == 1
    vp._PROBE_CACHE.clear()


def test_sondeo_real_no_deja_archivos(tmp_path):
    vp._PROBE_CACHE.clear()
    vp._probe_volume(tmp_path)
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".andromeda-probe-")]
    vp._PROBE_CACHE.clear()


# ── catálogo de plugins con huella ──────────────────────────────────────────────────────────────────────────────────
def _plugin(base: Path, pid: str, desc: str = "d") -> Path:
    d = base / pid
    (d / "skills" / "s1").mkdir(parents=True)
    (d / "skills" / "s1" / "SKILL.md").write_text("---\nname: s1\ndescription: x\n---\ncuerpo", encoding="utf-8")
    (d / "plugin.yaml").write_text(f"id: {pid}\nname: {pid}\ndescription: {desc}\n", encoding="utf-8")
    return d


def test_catalogo_cacheado_y_se_invalida_con_cambios_en_disco(tmp_path, monkeypatch):
    monkeypatch.setattr(pl, "SIG_TTL_S", 0.0)               # sin ventana de reutilización: cada lectura comprueba el disco
    base = tmp_path / "plugins"
    _plugin(base, "uno")
    a = pl.catalog(base)
    assert [p["id"] for p in a] == ["uno"] and a[0]["skills"] == ["s1"]
    a[0]["id"] = "mutado"                                            # el llamador puede mutar: la caché no se contamina
    assert pl.catalog(base)[0]["id"] == "uno"
    _plugin(base, "dos")                                             # plugin nuevo
    assert [p["id"] for p in pl.catalog(base)] == ["dos", "uno"]
    time.sleep(0.01)
    (base / "uno" / "plugin.yaml").write_text("id: uno\nname: Nuevo nombre\n", encoding="utf-8")   # manifiesto editado
    assert {p["id"]: p["name"] for p in pl.catalog(base)}["uno"] == "Nuevo nombre"
    (base / "uno" / "skills" / "s2").mkdir()                         # skill añadida
    (base / "uno" / "skills" / "s2" / "SKILL.md").write_text("x", encoding="utf-8")
    assert pl.catalog(base)[1]["skills"] == ["s1", "s2"]
    os.unlink(base / "uno" / "skills" / "s2" / "SKILL.md")           # SKILL.md quitado (la carpeta sigue)
    assert pl.catalog(base)[1]["skills"] == ["s1"]


def test_catalogo_errores_se_refrescan_en_acierto(tmp_path):
    base = tmp_path / "plugins"
    _plugin(base, "ok")
    mal = base / "mal"
    mal.mkdir()
    (mal / "plugin.yaml").write_text("id: mal\nmodes: [nada]\n", encoding="utf-8")
    pl.catalog(base)
    assert pl.catalog_errors()
    pl._ERRORS.clear()                                               # otro catálogo lo vació
    pl.catalog(base)                                                 # acierto de caché: devuelve los errores guardados
    assert any("mal" in e["dir"] for e in pl.catalog_errors())


# ── BM25: el conjunto de documentos memorizado no cambia el comportamiento ──────────────────────────────────────────────
def test_bm25_reindexar_borrar_y_podar_siguen_igual(tmp_path):
    from app.rag import bm25
    idx = bm25.BM25Index(tmp_path / "i.json", persist=False)
    assert idx.add_document("a", "gato perro casa jardín " * 80) > 0
    n1 = len(idx.chunks)
    idx.add_document("b", "coche moto bicicleta tren " * 80)
    idx.add_document("a", "gato " * 10)                              # re-indexar: sustituye, no duplica
    assert {c["doc_id"] for c in idx.chunks} == {"a", "b"}
    assert sum(1 for c in idx.chunks if c["doc_id"] == "a") < n1
    assert idx.remove_document("zzz") == 0                           # inexistente: nada
    assert idx.remove_document("b") > 0 and {c["doc_id"] for c in idx.chunks} == {"a"}
    assert idx.add_document("c", "   ") == 0                         # sin tokens: no figura
    assert "c" not in idx._doc_ids()
    assert all(idx.df[t] > 0 for t in idx.df)                        # df coherente tras borrar


def test_bm25_poda_por_tope_de_documentos(tmp_path, monkeypatch):
    from app.rag import bm25
    monkeypatch.setattr(bm25, "_MAX_DOCUMENTS", 5)
    idx = bm25.BM25Index(tmp_path / "i.json", persist=False)
    for i in range(12):
        idx.add_document(f"d{i}", f"tema{i} contenido único {i} " * 5)
    docs = {c["doc_id"] for c in idx.chunks}
    assert len(docs) <= 5 and "d11" in docs                          # se conservan los últimos (desempate por antigüedad)
    assert idx._doc_ids() == docs


def test_bm25_asignar_chunks_a_mano_reconstruye_el_conjunto(tmp_path):
    from app.rag import bm25
    idx = bm25.BM25Index(tmp_path / "i.json", persist=False)
    idx.add_document("a", "uno dos tres " * 30)
    idx.chunks = [{"id": "x#0", "doc_id": "x", "text": "t", "meta": {}, "len": 1, "tf": {"t": 1}}]   # como hacen algunos tests
    idx.df = bm25.Counter({"t": 1})
    assert idx._doc_ids() == {"x"}


# ── content_terms memorizada ────────────────────────────────────────────────────────────────────────────────────────
def test_content_terms_memoizada_igual_y_lista_independiente():
    from app.memory import ranking
    for t in ["Vivo en Lyon desde 2019", "trabajaba en Aritex", "", "the lived lives of 3 cats", "x" * 3000]:
        a = ranking.content_terms(t)
        assert a == list(ranking._content_terms(t))
        a.append("mutado")                                          # mutar lo devuelto no contamina la caché
        assert "mutado" not in ranking.content_terms(t)


def test_catalogo_reutiliza_la_huella_unos_segundos_y_se_invalida_a_demanda(tmp_path, monkeypatch):
    """5-dic: la huella recorre miles de archivos (~130 ms con el catálogo completo): dentro de SIG_TTL_S no se vuelve a calcular."""
    base = tmp_path / "plugins"
    _plugin(base, "uno")
    monkeypatch.setattr(pl, "SIG_TTL_S", 60.0)
    pl.invalidar_huella()
    llamadas = []
    real = pl._catalog_signature
    monkeypatch.setattr(pl, "_catalog_signature", lambda *a, **k: (llamadas.append(1), real(*a, **k))[1])
    assert [p["id"] for p in pl.catalog(base)] == ["uno"] and len(llamadas) == 1
    _plugin(base, "dos")
    assert [p["id"] for p in pl.catalog(base)] == ["uno"] and len(llamadas) == 1           # dentro de la ventana: no mira el disco
    pl.invalidar_huella()                                                                   # lo que hacen instalar / quitar plugin
    assert [p["id"] for p in pl.catalog(base)] == ["dos", "uno"] and len(llamadas) == 2
