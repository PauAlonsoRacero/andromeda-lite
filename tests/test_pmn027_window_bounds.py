"""PMN-027 — restaurar bounds en área visible (puro; espejo del frontend)."""
from app.core.window_bounds import restore_bounds

A = {"x": 0, "y": 0, "width": 1920, "height": 1040, "primary": True}
B = {"x": 1920, "y": 0, "width": 1280, "height": 720}


def test_dentro_no_cambia():
    r = restore_bounds({"x": 100, "y": 100, "width": 1000, "height": 700}, [A, B])
    assert r["changed"] is False and (r["x"], r["y"]) == (100, 100)


def test_monitor_quitado_va_al_principal_y_cabe():
    r = restore_bounds({"x": 2500, "y": 100, "width": 1000, "height": 700}, [A])
    assert r["moved_to_primary"] and r["changed"] and r["x"] + r["width"] <= 1920


def test_mayor_solape_y_recorte():
    r = restore_bounds({"x": 2000, "y": 50, "width": 2000, "height": 900}, [A, B])
    assert (r["width"], r["height"]) == (1280, 720) and r["x"] >= 1920 and r["y"] + r["height"] <= 720


def test_invalidos_y_sin_areas():
    assert restore_bounds({"x": "a"}, [A])["changed"] is True
    assert restore_bounds({"x": 1, "y": 1, "width": 5, "height": 5}, []) is None
    assert restore_bounds(None, [{"x": 0, "y": 0, "width": 0, "height": 0}]) is None
    assert restore_bounds({"x": -500, "y": -300, "width": 800, "height": 600}, [A])["x"] == 0
