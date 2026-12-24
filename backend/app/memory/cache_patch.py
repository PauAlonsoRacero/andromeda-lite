"""cache_patch.py — R8: actualización INCREMENTAL de la caché semántica (`SemanticMemoryStore._cache`).

Antes, cada escritura propia invalidaba la caché y la siguiente consulta recargaba TODAS las filas (41/171/688 ms con 1k/5k/20k
recuerdos; 2 s con 30k). Aquí solo se vuelve a leer la(s) fila(s) afectada(s): se añade, se reemplaza o se quita en el sitio.
Si la caché no está al día (otro proceso escribió, generación distinta) no se toca y la siguiente consulta recarga completa, como antes.
"""
from __future__ import annotations

ROW_SQL = ("SELECT id, content, category, source, importance, created_at, valid_until, vec, vec_scheme, origin, scope, belief, "
           "expires_at, event_date FROM memories WHERE id=? AND (valid_until IS NULL OR valid_until='') "
           "AND COALESCE(belief,'')<>'rejected'")


def patch(store, ids) -> bool:
    """Refresca en la caché las filas `ids` (alta, cambio o baja según siga cumpliendo el filtro de filas activas).
    Devuelve True si se hizo incremental; False si cayó a invalidación completa (`_touch`)."""
    from app.memory.store import _Row
    with store._lock:                                              # noqa: SLF001
        ca = store._cache                                          # noqa: SLF001
        try:
            c = store._db()                                        # noqa: SLF001
            dv = c.execute("PRAGMA data_version").fetchone()[0]
        except Exception:                                          # noqa: BLE001
            store._touch()                                         # noqa: SLF001
            return False
        if ca is None or ca["gen"] != store._gen or ca["dv"] != dv:    # noqa: SLF001 — caché ya obsoleta: recarga completa
            store._touch()                                         # noqa: SLF001
            return False
        rows, inv = ca["rows"], ca["inv"]
        quitar = False
        for mid in ids:
            fila = c.execute(ROW_SQL, (mid,)).fetchone()
            pos = next((i for i, r in enumerate(rows) if r.id == mid), None)
            if fila is None:
                if pos is not None:
                    del rows[pos]
                    quitar = True
            else:
                nueva = _Row(fila)
                if pos is None:
                    rows.append(nueva)
                    for t in nueva.terms:
                        inv.setdefault(t, set()).add(len(rows) - 1)
                else:
                    rows[pos] = nueva                              # el contenido no cambia en el sitio: términos intactos
        if quitar:                                                 # los índices de fila se desplazan: se rehace solo el índice invertido
            inv.clear()
            for i, r in enumerate(rows):
                for t in r.terms:
                    inv.setdefault(t, set()).add(i)
        ca["bm25"] = ca["bm25t"] = None                            # los BM25 dependen de todo el corpus: se reconstruyen en la siguiente búsqueda
        store._gen += 1                                            # noqa: SLF001
        ca["gen"] = store._gen                                     # noqa: SLF001
        return True
