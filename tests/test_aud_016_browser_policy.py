"""AUD-016 (parte verificable sin webview): DNS fuera del event loop, política sobre TODAS las direcciones y sin popups.
Redirecciones/subrecursos/popups reales del webview (desktop.py) NO se prueban aquí."""
import asyncio
import socket
import time

from app.browser import policy


def _gai(*ips):
    return lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80)) for ip in ips]


def test_perfil_sin_popups_que_escapen():
    p = policy.profile()
    assert "popups" not in p["sandbox"] and p["popups"] == "deny" and "allow-same-origin" not in p["sandbox"]


def test_dns_con_direccion_privada_mezclada_se_bloquea(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _gai("93.184.216.34", "127.0.0.1"))
    assert policy.reason("http://rebind.example/") == "private_network"


def test_dns_lento_no_bloquea_el_event_loop(monkeypatch):
    def lento(*a, **k):
        time.sleep(0.4)
        return _gai("93.184.216.34")()
    monkeypatch.setattr(socket, "getaddrinfo", lento)

    async def main():
        ticks = 0

        async def latido():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.02)
                ticks += 1
        t = asyncio.create_task(latido())
        r = await policy.areason("http://lento.example/")
        t.cancel()
        return r, ticks

    r, ticks = asyncio.run(main())
    assert r is None and ticks >= 5                    # el loop siguió latiendo mientras resolvía


def test_dns_que_no_contesta_falla_cerrado(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: time.sleep(0.5) or _gai("93.184.216.34")())
    assert asyncio.run(policy.areason("http://colgado.example/", timeout=0.1)) == "unresolved"
