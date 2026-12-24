"""SEC-06 / G-021 (Plan Maestro v10): el limitador no crece sin fin y cada cubo es independiente."""
import time

from app.middleware import RateLimitMiddleware


def _mw():
    return RateLimitMiddleware(app=lambda *a: None)


def test_las_claves_caducadas_se_purgan():
    mw = _mw()
    viejo = time.time() - 3600
    for i in range(5000):
        mw._counters[(f"10.0.{i // 250}.{i % 250}", "default")] = [viejo]
    mw._purge(time.time(), force=True)
    assert len(mw._counters) == 0


def test_tope_de_claves_vivas_descarta_las_mas_antiguas():
    mw = _mw()
    ahora = time.time()
    for i in range(mw.MAX_KEYS + 500):
        mw._counters[(f"ip{i}", "default")] = [ahora - 30 + i * 1e-6]
    mw._purge(ahora, force=True)
    assert len(mw._counters) <= mw.MAX_KEYS
    assert ("ip0", "default") not in mw._counters and (f"ip{mw.MAX_KEYS + 499}", "default") in mw._counters


def test_los_cubos_son_por_ruta():
    mw = _mw()
    assert mw._get_path_key("/api/chat") == "/api/chat"
    assert mw._get_path_key("/api/sandbox/run") == "/api/sandbox/run"
    assert mw._get_path_key("/api/uistate/x") == "default"


def _req(token=None, ip="127.0.0.1", session_token="tok-valido-123"):
    from types import SimpleNamespace
    h = {"x-andromeda-token": token} if token else {}
    return SimpleNamespace(headers=h, cookies={}, client=SimpleNamespace(host=ip),
                           app=SimpleNamespace(state=SimpleNamespace(session_token=session_token)))


def test_la_identidad_es_la_sesion_y_no_la_ip_local():
    mw = _mw()
    a = mw._identity(_req("tok-valido-123"))
    assert a.startswith("sesion:") and "tok-valido-123" not in a
    assert mw._identity(_req(None)) == "127.0.0.1"


def test_tokens_inventados_no_abren_cubos_nuevos():
    mw = _mw()
    assert {mw._identity(_req(f"falso-{i}")) for i in range(50)} == {"127.0.0.1"}
