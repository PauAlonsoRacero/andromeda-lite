"""Fase 0.2 — CSP con frame-ancestors, sin imágenes remotas, y token/host/origen ya cubiertos por test_security_f21_f43."""
from app.middleware_security import content_security_policy


def _csp():
    return content_security_policy("<html><head></head><body></body></html>")


def test_csp_impide_que_otros_sitios_incrusten_la_app():
    assert "frame-ancestors 'self'" in _csp()


def test_csp_no_permite_imagenes_ni_conexiones_remotas():
    csp = _csp()
    assert "img-src 'self' data: blob:" in csp
    assert "connect-src 'self'" in csp
    assert "default-src 'self'" in csp
    # PANE-03: el visor integrado solo enmarca servidores de desarrollo en loopback; es lo ÚNICO remoto-con-comodín que admite la CSP
    loopback = "frame-src 'self' http://localhost:* http://127.0.0.1:*"
    assert loopback in csp
    resto = csp.replace(loopback, "frame-src 'self'")
    assert "http:" not in resto and "https:" not in resto and "*" not in resto.replace("sha256", "")
