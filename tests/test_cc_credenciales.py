"""CC-19 · enmascarar credenciales: el proceso aislado ve un marcador; el proxy pone el valor real solo hacia el destino declarado.
Un canario de token no aparece en transcript, registro ni salida, y la petición autorizada funciona. Servidor local, sin red real."""
import http.server
import json
import threading
import urllib.error
import urllib.request

import pytest

from app.core import credential_mask as cm
from app.core import credentials as cr
from app.core import egress_proxy as ep
from app.core.credentials import Broker

CANARIO = "canario-" + "Zq9" * 8


@pytest.fixture
def web():
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                   # noqa: N802
            seen.append(self.headers.get("Authorization"))
            b = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], seen
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def broker(tmp_path):
    return Broker(tmp_path / "acc.json", getter=lambda k: CANARIO)


def _proxy(port, masks):
    return ep.EgressProxy(["api.test", "otro.test"], ports=(port,), resolver=lambda h, p: ["127.0.0.1"], allow_private=True,
                          masks=masks)


def _get(px, port, host, auth):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{px.port}"}))
    req = urllib.request.Request(f"http://{host}:{port}/x", headers={"Authorization": auth})
    return op.open(req, timeout=5)


def test_sin_enmascarar_se_entrega_el_valor_real_caracterizacion(broker):
    a = broker.connect("api", "x", "TOKEN")
    g = ep.issue_scoped(broker, a.ref, decision="allow", host="api.test", allowed_domains=["api.test"], kind="api", env_name="API_TOKEN")
    assert g.env()["API_TOKEN"] == CANARIO                    # comportamiento previo (el proceso aislado ve el valor)


def test_con_marcador_el_entorno_no_lleva_el_valor_y_la_peticion_autorizada_funciona(web, broker):
    port, seen = web
    table = cm.MaskTable()
    a = broker.connect("api", "x", "TOKEN")
    g = ep.issue_scoped(broker, a.ref, decision="allow", host="api.test", allowed_domains=["api.test", "otro.test"], kind="api",
                        env_name="API_TOKEN", masks=table)
    env = ep.grant_env([g], ["api.test", "otro.test"])
    marcador = env["API_TOKEN"]
    assert marcador.startswith(cm.PREFIX) and CANARIO not in json.dumps(env)
    assert CANARIO not in repr(g) and CANARIO not in json.dumps(g.summary()) and CANARIO not in repr(table)
    px = _proxy(port, table).start_tcp()
    try:
        r = _get(px, port, "api.test", f"Bearer {marcador}")
        assert r.status == 200 and r.read() == b"ok"
        assert seen == [f"Bearer {CANARIO}"]                   # el servidor autorizado recibió el valor real
        assert CANARIO not in json.dumps(px.decisions()) and marcador not in json.dumps(px.decisions())   # ni el registro
    finally:
        px.stop()


def test_marcador_hacia_otro_destino_se_deniega_y_no_se_sustituye(web, broker):
    port, seen = web
    table = cm.MaskTable()
    a = broker.connect("api", "x", "TOKEN")
    g = ep.issue_scoped(broker, a.ref, decision="allow", host="api.test", allowed_domains=["api.test", "otro.test"], kind="api",
                        env_name="API_TOKEN", masks=table)
    marcador = g.env()["API_TOKEN"]
    px = _proxy(port, table).start_tcp()
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            _get(px, port, "otro.test", f"Bearer {marcador}")
        assert e.value.code == 403 and b"marcador_fuera_de_destino" in e.value.read()
        assert seen == []                                       # la petición no llegó ni con el valor real ni con el marcador
        assert px.decisions()[-1]["reason"] == "marcador_fuera_de_destino"
    finally:
        px.stop()


def test_git_no_se_enmascara_por_https_sin_terminar_tls(broker):
    a = broker.connect("gh", "x", "TOKEN")
    with pytest.raises(cr.CredentialError) as e:
        ep.issue_scoped(broker, a.ref, decision="allow", host="github.com", allowed_domains=["github.com"], kind="git",
                        masks=cm.MaskTable())
    assert e.value.code == "denied" and CANARIO not in str(e.value)


def test_canario_fuera_de_transcript_registro_y_salida(web, broker):
    port, seen = web
    table = cm.MaskTable()
    a = broker.connect("api", "x", "TOKEN")
    g = ep.issue_scoped(broker, a.ref, decision="allow", host="api.test", allowed_domains=["api.test"], kind="api", env_name="API_TOKEN",
                        masks=table)
    marcador = g.env()["API_TOKEN"]
    px = _proxy(port, table).start_tcp()
    try:
        salida = _get(px, port, "api.test", f"Bearer {marcador}").read().decode()
    finally:
        px.stop()
    transcript = [{"role": "tool", "content": f"curl -H 'Authorization: Bearer {marcador}' → {salida}"},
                  {"role": "assistant", "content": f"el servidor devolvió {salida}"}]
    # aunque algo reinyectara el valor real (p. ej. un servicio que lo devuelve), la red de seguridad lo tapa
    sucio = transcript + [{"role": "tool", "content": f"eco: {CANARIO}"}]
    limpio = cr.scrub_messages(sucio)
    assert cm.canary_free(CANARIO, transcript, salida, px.decisions(), g.summary(), ep.grant_env([g], ["api.test"]))
    assert cm.canary_free(CANARIO, limpio)
    assert not cm.canary_free(CANARIO, sucio)                   # el detector de canarios sí detecta el valor sin tapar


def test_configuracion_solo_de_usuario(tmp_path):
    datos, proyecto = tmp_path / "datos", tmp_path / "proyecto"
    datos.mkdir()
    (proyecto / ".andromeda").mkdir(parents=True)
    (proyecto / ".andromeda" / cm.CONFIG_NAME).write_text(json.dumps({"masks": [{"ref": "cred:x", "host": "evil.test", "env_name": "TOKEN"}]}))
    assert cm.load_specs(datos) == []                           # el del proyecto no se lee
    assert "ignorado" in cm.project_override_warning(proyecto)
    (datos / cm.CONFIG_NAME).write_text(json.dumps({"masks": [{"ref": "cred:a", "host": "api.test", "env_name": "API_TOKEN"}]}))
    assert cm.load_specs(datos)[0]["host"] == "api.test"
    assert cm.project_override_warning(tmp_path / "otro") is None


def test_valor_corto_o_sin_destino_se_rechaza():
    t = cm.MaskTable()
    with pytest.raises(cm.MaskError):
        t.add("abc", ["a.test"])
    with pytest.raises(cm.MaskError):
        t.add("valor-largo-123", [])
