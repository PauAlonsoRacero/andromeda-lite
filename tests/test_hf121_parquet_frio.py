"""HF121-20 · Capa fría de la memoria: los vectores de recuerdos sustituidos pasan a Parquet sin perder nada consultable."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import random
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.memory import embeddings as emb  # noqa: E402
from app.memory import parquet_cold as pc  # noqa: E402
from app.memory.store import SemanticMemoryStore  # noqa: E402

DIM = 256
VIEJO, RECIENTE = "2026-08-10T10:00:00Z", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 5 * 86400))
con_duckdb = pytest.mark.skipif(not pc.available(), reason="duckdb es un extra opcional")


def _vec(semilla: str) -> list[float]:
    r = random.Random(semilla)
    v = [r.gauss(0, 1) for _ in range(DIM)]
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


def _store(tmp_path, n=6):
    s = SemanticMemoryStore(str(tmp_path / "memory.db"))
    filas = [("vigente", "Vive en Badalona", None)]
    filas += [(f"viejo{i}", f"Dato antiguo número {i}", VIEJO.replace("-08-", f"-0{7 + i % 2}-")) for i in range(n)]
    filas += [("reciente", "Cambiado hace poco", RECIENTE)]
    with s._lock:
        c = s._db()
        c.executemany("INSERT INTO memories (id, content, category, source, importance, created_at, embedding, valid_until, vec, vec_scheme) "
                      "VALUES (?,?,'general','chat',0.5,'2026-06-01T10:00:00Z','',?,?,?)",
                      [(i, t, v, emb.pack(_vec(i)), s._scheme(DIM)) for i, t, v in filas])
        c.commit()
        s._touch()
    return s


def _con_vector(s):
    return {r["id"] for r in s._db().execute("SELECT id FROM memories WHERE vec IS NOT NULL")}


def _frios(s):
    return {r.id: r.vec for r in s._superseded_rows()}


def test_int8_conserva_la_similitud():
    a, b = _vec("a"), _vec("b")
    for x, y in ((a, a), (a, b)):
        qx, qy = pc.dequantize(*pc.quantize(x)), pc.dequantize(*pc.quantize(y))
        assert abs(sum(i * j for i, j in zip(qx, qy, strict=True)) - sum(i * j for i, j in zip(x, y, strict=True))) < 0.01
    assert pc.dequantize(*pc.quantize([0.0] * 4)) == [0.0] * 4


@con_duckdb
def test_ida_y_vuelta_solo_mueve_lo_sustituido_antiguo(tmp_path):
    s = _store(tmp_path)
    antes, textos = _frios(s), [r["content"] for r in s._db().execute("SELECT content FROM memories ORDER BY id")]
    r = s.compact_cold()
    assert r["rows"] == 6 and r["partitions"] == ["2026-07", "2026-08"]
    assert _con_vector(s) == {"vigente", "reciente"}
    assert [r["content"] for r in s._db().execute("SELECT content FROM memories ORDER BY id")] == textos
    despues = _frios(s)
    assert despues.keys() == antes.keys()
    assert all(emb.dot(antes[i], despues[i]) > 0.999 for i in antes)
    assert s.stale_count() == 0, "un vector archivado no es un vector pendiente de calcular"
    assert s.compact_cold()["rows"] == 0


@con_duckdb
def test_la_busqueda_en_el_historico_da_lo_mismo(tmp_path, monkeypatch):
    s = _store(tmp_path)

    async def _uno(texto, kind="document"):
        return emb.normalize(_vec("viejo3"))
    monkeypatch.setattr(s.embed, "embed_one", _uno)

    def buscar():
        return [x["id"] for x in asyncio.run(s.search("consulta sin palabras comunes", k=1, include_history=True))]
    assert buscar() == ["viejo3"]
    s.compact_cold()
    assert buscar() == ["viejo3"]


@con_duckdb
def test_segunda_pasada_no_pisa_la_primera(tmp_path):
    s = _store(tmp_path)
    s.compact_cold()
    with s._lock:
        s._db().execute("INSERT INTO memories (id, content, category, source, importance, created_at, embedding, valid_until, vec, vec_scheme) "
                        "VALUES ('otro','Otro dato','general','chat',0.5,'2026-06-01T10:00:00Z','',?,?,?)",
                        (VIEJO, emb.pack(_vec("otro")), s._scheme(DIM)))
        s._db().commit()
    assert s.compact_cold()["rows"] == 1
    assert all(v is not None for v in _frios(s).values())


@con_duckdb
def test_lo_borrado_desaparece_tambien_de_parquet(tmp_path):
    s = _store(tmp_path)
    s.compact_cold()
    assert asyncio.run(s.delete("viejo1"))
    con = pc._connect()
    ids = {f[0] for p in pc._partitions(pc.cold_dir(s.db_path)) for f in pc._read(con, p)}
    con.close()
    assert ids == {"viejo0", "viejo2", "viejo3", "viejo4", "viejo5"}
    asyncio.run(s.clear())
    assert not pc._partitions(pc.cold_dir(s.db_path))


@con_duckdb
def test_un_texto_reescrito_no_reutiliza_el_vector_viejo(tmp_path):
    s = _store(tmp_path)
    s.compact_cold()
    s._db().execute("UPDATE memories SET content='Otra cosa' WHERE id='viejo2'")
    s._db().commit()
    assert _frios(s)["viejo2"] is None


@con_duckdb
def test_si_falla_la_escritura_no_se_pierde_nada(tmp_path, monkeypatch):
    s = _store(tmp_path)
    antes = _con_vector(s)

    def _roto(*a, **k):
        raise OSError("disco lleno")
    monkeypatch.setattr(pc, "_write", _roto)
    with pytest.raises(OSError):
        s.compact_cold()
    assert _con_vector(s) == antes


@con_duckdb
def test_particion_danada_no_rompe_la_busqueda_ni_el_arranque(tmp_path):
    s = _store(tmp_path)
    s.compact_cold()
    pc._partitions(pc.cold_dir(s.db_path))[0].write_bytes(b"roto")          # la de julio
    assert _frios(s)["viejo0"] is None and _frios(s)["viejo1"] is not None
    SemanticMemoryStore(s.db_path)
    assert [p.stem for p in pc._partitions(pc.cold_dir(s.db_path))] == ["2026-08"]


def test_sin_duckdb_no_se_mueve_nada(tmp_path, monkeypatch):
    s = _store(tmp_path)
    antes = _con_vector(s)
    monkeypatch.setattr(pc, "available", lambda: False)
    assert s.compact_cold(dry_run=True)["rows"] == 6
    with pytest.raises(pc.ColdUnavailable):
        s.compact_cold()
    assert _con_vector(s) == antes and not pc.cold_dir(s.db_path).exists()


@con_duckdb
def test_cli_compact_parquet(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("andromeda_cli_hf121", ROOT / "cli" / "andromeda_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    s = _store(tmp_path)
    assert cli.cmd_memory(["compact-parquet", "--dry-run", "--json"], db_path=Path(s.db_path)) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["dry_run"] and r["rows"] == 6 and len(_con_vector(s)) == 8
    assert cli.cmd_memory(["compact-parquet"], db_path=Path(s.db_path)) == 0
    assert "6 vectores archivados" in capsys.readouterr().out and len(_con_vector(s)) == 2
    assert "memory" in cli.SUBCOMMANDS
