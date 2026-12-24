#!/usr/bin/env python3
"""perf_micro.py — PERF-ARCH 2: microbenchmarks A/B de las mejoras del 1-dic (antes vs después EN LA MISMA EJECUCIÓN).

  python scripts/perf_micro.py [repeticiones]
Cada caso compara la ruta vieja (reconstruida aquí) con la actual del código:
  detect_lang      historial de 30 mensajes re-estimado 15 turnos: regex directa vs memoizada
  skills_registro  construir el registro dos veces (antes: __init__ + set_extra_dirs) vs una con extra_dirs
  memories_root    SELECT ... WHERE root_id=? en 20 000 recuerdos, sin índice vs con idx_memories_root
  memoria_recarga  recomponer la caché de 1 500 recuerdos tras escribir uno: sin vs con content_terms memorizada
  version_probe    VersionStore: sondeo real (crea y borra un archivo) vs sondeo memorizado por volumen
Devuelve JSON con medianas en ms. No arranca el servidor ni necesita Ollama.
"""
import json
import os
import statistics
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))
N = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 5


def med(fn, n=N):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1e3)
    return round(statistics.median(ts), 3)


def caso_detect_lang():
    from app.context import meter
    msgs = [("Explica qué hace la función de el archivo notas y por qué falla con los datos " * 3 + str(i)) for i in range(30)]
    meter._LANG_CACHE.clear()

    def antes():
        for _ in range(15):
            for m in msgs:
                meter._detect_lang(m)

    def despues():
        for _ in range(15):
            for m in msgs:
                meter.detect_lang(m)
    return {"antes_ms": med(antes), "despues_ms": med(despues)}


def caso_skills():
    from pathlib import Path

    from app import plugins as pl
    from app.skills.loader import SkillRegistry
    cfg = Path(REPO) / "config"
    skills, plugins = cfg / "skills", cfg / "plugins"
    with tempfile.TemporaryDirectory() as d:
        extra = pl.enabled_skill_dirs(plugins, Path(d))

        def antes():
            SkillRegistry(skills, user_skills_dir=Path(d) / "u").set_extra_dirs(extra)

        def despues():
            SkillRegistry(skills, user_skills_dir=Path(d) / "u", extra_dirs=extra)
        return {"antes_ms": med(antes, 3), "despues_ms": med(despues, 3), "extra_dirs": len(extra)}


def caso_memories_root():
    import sqlite3
    with tempfile.TemporaryDirectory() as d:
        from app.memory.store import SemanticMemoryStore as MemoryStore
        s = MemoryStore(os.path.join(d, "m.db"))
        c = sqlite3.connect(os.path.join(d, "m.db"))  # open_db-ok
        c.execute("DROP INDEX IF EXISTS idx_memories_root")
        cols = [r[1] for r in c.execute("PRAGMA table_info(memories)")]
        base = {r[1]: r for r in c.execute("PRAGMA table_info(memories)")}
        filas = []
        for i in range(20000):
            filas.append({"id": f"id{i}", "content": f"recuerdo {i}", "root_id": f"id{i}"})
        notnull = [k for k, v in base.items() if v[3] and v[4] is None and k not in ("id", "content")]
        for k in notnull:
            for f in filas:
                f[k] = 0 if base[k][2].upper().startswith("INT") or base[k][2].upper() == "REAL" else "x"
        use = [k for k in cols if k in filas[0]]
        c.executemany(f"INSERT INTO memories({','.join(use)}) VALUES({','.join('?' * len(use))})", [[f[k] for k in use] for f in filas])
        c.commit()

        def consulta():
            for i in range(0, 20000, 40):
                c.execute("SELECT content FROM memories WHERE root_id=? AND id<>?", (f"id{i}", f"id{i}")).fetchall()
        antes = med(consulta, 3)
        s2 = MemoryStore(os.path.join(d, "m.db"))          # reabrir el almacén: debe crear el índice él solo
        tiene = any(r[1] == "idx_memories_root" for r in c.execute("PRAGMA index_list(memories)"))
        despues = med(consulta, 3)
        c.close()
        del s, s2
        return {"antes_ms": antes, "despues_ms": despues, "consultas": 500, "indice_creado_por_el_almacen": tiene}


def caso_memoria_recarga():
    """Cada escritura de un recuerdo invalida la caché de filas: la siguiente consulta recompone TODAS (content_terms por fila)."""
    import asyncio
    import random

    from app.memory import ranking
    from app.memory.store import SemanticMemoryStore
    random.seed(2)
    words = [f"tema{i}" for i in range(800)]

    async def montar(d):
        s = SemanticMemoryStore(os.path.join(d, "m.db"))
        for i in range(1500):
            await s.add_fact(" ".join(random.choice(words) for _ in range(12)) + f" hecho {i}", source="chat")
        return s
    with tempfile.TemporaryDirectory() as d:
        os.environ.setdefault("OLLAMA_HOST", "http://127.0.0.1:9")
        s = asyncio.run(montar(d))

        def recarga():
            s._touch()
            s._load()
        despues = med(recarga, 5)
        original = ranking._content_terms_cached
        ranking._content_terms_cached = ranking._content_terms          # ruta vieja: sin memoria
        try:
            antes = med(recarga, 5)
        finally:
            ranking._content_terms_cached = original
        return {"antes_ms": antes, "despues_ms": despues, "recuerdos": 1500}


def caso_version_probe():
    from pathlib import Path

    from app.core import version_store as vs
    with tempfile.TemporaryDirectory() as d:
        vs._PROBE_CACHE.clear()

        def antes():
            for _ in range(20):
                vs._probe_volume_uncached(Path(d))

        def despues():
            for _ in range(20):
                vs._probe_volume(Path(d))
        return {"antes_ms": med(antes), "despues_ms": med(despues), "sondeos": 20}


if __name__ == "__main__":
    out = {}
    for nombre, fn in [("detect_lang", caso_detect_lang), ("skills_registro", caso_skills), ("memories_root", caso_memories_root),
                       ("version_probe", caso_version_probe), ("memoria_recarga", caso_memoria_recarga)]:
        try:
            out[nombre] = fn()
        except Exception as exc:  # noqa: BLE001 — un caso roto no tapa los demás
            out[nombre] = {"error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(out, indent=1))
