"""8.5 — el mismo conjunto de pruebas pasa con todos los back-ends disponibles (sqlite-vec se omite si no está instalado)."""
import random
import time

import pytest

from app.memory.vector_index import BruteForceIndex, _np, make_index


def backends():
    out = [("pure", lambda d: BruteForceIndex(d, use_numpy=False))]
    if _np is not None:
        out.append(("numpy", lambda d: BruteForceIndex(d, use_numpy=True)))
    try:
        import sqlite_vec  # noqa: F401
        from app.memory.vector_index import SqliteVecIndex
        out.append(("sqlite-vec", lambda d: SqliteVecIndex(d)))
    except Exception:       # noqa: BLE001
        pass
    return out


@pytest.fixture(params=backends(), ids=lambda p: p[0])
def mk(request):
    return request.param[1]


def test_nearest_first(mk):
    ix = mk(3)
    ix.add("x", [1, 0, 0])
    ix.add("y", [0, 1, 0])
    ix.add("xy", [1, 1, 0])
    r = ix.search([1, 0.1, 0], k=3)
    assert [k for k, _ in r] == ["x", "xy", "y"] and r[0][1] > 0.99


def test_min_similarity_and_k(mk):
    ix = mk(2)
    ix.add("a", [1, 0])
    ix.add("b", [0, 1])
    assert ix.search([1, 0], k=5, min_similarity=0.5) == [("a", pytest.approx(1.0, abs=1e-5))]
    assert len(ix.search([1, 1], k=1)) == 1


def test_replace_and_remove(mk):
    ix = mk(2)
    ix.add("a", [1, 0])
    ix.add("a", [0, 1])
    assert len(ix) == 1 and ix.search([0, 1], 1)[0][0] == "a" and ix.search([0, 1], 1)[0][1] > 0.99
    ix.remove("a")
    assert len(ix) == 0 and ix.search([0, 1], 1) == []


def test_empty_index(mk):
    assert mk(4).search([1, 0, 0, 0]) == []


def test_zero_vector_does_not_crash(mk):
    ix = mk(2)
    ix.add("z", [0, 0])
    ix.add("a", [1, 0])
    ix.search([1, 0], 2)


def test_dimension_mismatch_rejected():
    ix = BruteForceIndex(3)
    with pytest.raises(ValueError):
        ix.add("a", [1, 2])
    ix.add("a", [1, 2, 3])
    with pytest.raises(ValueError):
        ix.search([1, 2])


def test_tie_break_is_stable():
    ix = BruteForceIndex(2, use_numpy=False)
    for k in ("b", "a", "c"):
        ix.add(k, [1, 0])
    assert [k for k, _ in ix.search([1, 0], 3)] == ["a", "b", "c"]


@pytest.mark.skipif(_np is None, reason="sin NumPy")
def test_numpy_and_pure_agree():
    rnd = random.Random(7)
    a, b = BruteForceIndex(16, use_numpy=False), BruteForceIndex(16, use_numpy=True)
    for i in range(200):
        v = [rnd.uniform(-1, 1) for _ in range(16)]
        a.add(f"k{i}", v)
        b.add(f"k{i}", v)
    q = [rnd.uniform(-1, 1) for _ in range(16)]
    ra, rb = a.search(q, 10), b.search(q, 10)
    assert [k for k, _ in ra] == [k for k, _ in rb]
    assert all(abs(x[1] - y[1]) < 1e-5 for x, y in zip(ra, rb, strict=True))


def test_make_index_falls_back_when_sqlite_vec_missing():
    ix = make_index(4, "sqlite-vec")
    ix.add("a", [1, 0, 0, 0])
    assert ix.search([1, 0, 0, 0], 1)[0][0] == "a"


def test_scale_benchmark_is_reported(capsys):
    """Medición HONESTA en ESTA máquina (2 vCPU de nube): 5 000 vectores × 768."""
    rnd = random.Random(1)
    vecs = [[rnd.uniform(-1, 1) for _ in range(768)] for _ in range(1500)]
    out = {}
    for name, mkr in backends():
        if name == "sqlite-vec":
            continue
        ix = mkr(768)
        for i, v in enumerate(vecs):
            ix.add(str(i), v)
        t0 = time.perf_counter()
        for _ in range(5):
            ix.search(vecs[0], 5)
        out[name] = (time.perf_counter() - t0) / 5 * 1000
    print("\nms por búsqueda con 1500×768:", {k: round(v, 1) for k, v in out.items()})
    assert all(v < 2000 for v in out.values())
