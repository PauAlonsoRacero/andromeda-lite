"""P71 — broker de credenciales y cuentas."""
import json
import os
import sys

import pytest

from app.core import credentials as cr
from app.core.credentials import Broker, CredentialError

VAL = "tok-" + "Q7" * 12


class Dec:
    def __init__(self, kind):
        self.kind = kind


@pytest.fixture
def br(tmp_path):
    llamadas = []

    def getter(k):
        llamadas.append(k)
        return {"GITHUB_TOKEN": VAL, "OTRA_CUENTA": "otro-" + "x" * 20}.get(k)
    b = Broker(tmp_path / "accounts.json", getter=getter, clock=lambda: 1000.0)
    b.llamadas = llamadas
    return b


def test_denegada_no_consulta_el_secreto(br):
    a = br.connect("github", "pau@trabajo", "GITHUB_TOKEN")
    for k in ("deny", "ask"):
        with pytest.raises(CredentialError) as e:
            br.resolve(a.ref, decision=Dec(k))
        assert e.value.code == "denied"
    assert br.llamadas == []
    assert br.resolve(a.ref, decision=Dec("allow")) == VAL and br.llamadas == ["GITHUB_TOKEN"]


def test_revocacion_entre_aprobacion_y_ejecucion(br):
    a = br.connect("github", "x", "GITHUB_TOKEN")
    b = br.bind(a.ref, "repo:pau/web", "contenido final")
    br.revoke(a.ref)
    with pytest.raises(CredentialError) as e:
        br.resolve(a.ref, decision=Dec("allow"), binding=b, destination="repo:pau/web", content="contenido final")
    assert e.value.code == "revoked" and br.llamadas == []


def test_expirado_proveedor_caido_y_refresco_fallido(tmp_path):
    a_b = Broker(tmp_path / "a.json", getter=lambda k: (_ for _ in ()).throw(ConnectionError(f"caído con {VAL}")), clock=lambda: 50.0)
    a = a_b.connect("gh", "x", "GITHUB_TOKEN", expires_at=10.0)
    with pytest.raises(CredentialError) as e:
        a_b.resolve(a.ref, decision=Dec("allow"))
    assert e.value.code == "expired"

    def falla(_acc):
        raise TimeoutError(VAL)
    with pytest.raises(CredentialError) as e:
        a_b.renew(a.ref, falla, expires_at=999.0)
    assert e.value.code == "refresh_failed" and VAL not in str(e.value)
    a_b.renew(a.ref, lambda _a: None, expires_at=999.0)
    with pytest.raises(CredentialError) as e:
        a_b.resolve(a.ref, decision=Dec("allow"))
    assert e.value.code == "provider" and VAL not in str(e.value)


def test_cambio_de_cuenta_y_de_contenido_invalidan_la_aprobacion(br):
    a = br.connect("github", "personal", "GITHUB_TOKEN")
    b = br.bind(a.ref, "repo:pau/web", "v1")
    with pytest.raises(CredentialError) as e:
        br.resolve(a.ref, decision=Dec("allow"), binding=b, destination="repo:pau/web", content="v2")
    assert e.value.code == "binding"
    with pytest.raises(CredentialError):
        br.resolve(a.ref, decision=Dec("allow"), binding=b, destination="repo:otro/web", content="v1")
    br.switch(a.ref, key="OTRA_CUENTA", label="trabajo")
    with pytest.raises(CredentialError) as e:
        br.resolve(a.ref, decision=Dec("allow"), binding=b, destination="repo:pau/web", content="v1")
    assert e.value.code == "binding"
    assert br.describe(a.ref)["label"] == "trabajo"                   # se muestra cuenta y destino, nunca el valor


def test_secreto_en_error_se_filtra_en_todas_las_superficies(br, monkeypatch):
    a = br.connect("github", "x", "GITHUB_TOKEN")
    v = br.resolve(a.ref, decision=Dec("allow"))
    msg = f"HTTP 401 con cabecera Authorization: Bearer {v}"
    from app.core import support_report
    from app.core.incidents import anonymize
    from app.core.runs.events import redact
    from app.mcp.spill import redact_secrets
    assert v not in redact(msg) and v not in json.dumps(redact({"error": msg}))
    assert v not in support_report.sanitize(msg) and v not in anonymize(msg) and v not in redact_secrets(msg)[0]
    assert v not in str(CredentialError("provider", msg))
    from app.observability import diagnostics as diag
    vistos = []
    monkeypatch.setattr(diag, "_enabled", True)
    monkeypatch.setattr(diag, "_to_file", lambda ev: vistos.append(ev))
    diag.log("mcp", "fallo", detail=msg)
    assert vistos and v not in vistos[-1]["detail"]


def test_metadatos_sin_secretos_y_permisos(br):
    br.connect("github", "x", "GITHUB_TOKEN")
    txt = br.path.read_text()
    assert VAL not in txt and "GITHUB_TOKEN" in txt
    if sys.platform != "win32":
        assert oct(os.stat(br.path).st_mode & 0o777) == "0o600"
    assert Broker(br.path).get(json.loads(txt)[0]["id"]).provider == "github"   # se recarga


def test_referencia_inexistente_y_nombre_de_clave_invalido(br):
    with pytest.raises(CredentialError):
        br.resolve("cred:nada", decision=Dec("allow"))
    with pytest.raises(ValueError):
        br.connect("x", "y", "PATH")                                        # variables peligrosas, rechazadas
    cr._LIVE.clear()
