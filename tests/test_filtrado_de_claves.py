"""Una sola lista de formatos para registros, informes, memoria y chats compartidos. Las claves son inventadas y se montan por trozos."""
import time

import pytest

from app.security.log_redaction import sanitize
from app.security.redact import mask_all, redact_secrets

R = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"
H = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
VALORES = {
    "openai": "sk-" + "proj-" + R, "stripe": "sk_" + "live_" + R[:24], "webhook": "whsec_" + R[:32],
    "github": "gh" + "p_" + R[:36], "github_fino": "github" + "_pat_" + R, "gitlab": "gl" + "pat-" + R[:20],
    "aws": "AK" + "IA" + "Z9Y8X7W6V5U4T3S2", "aws_temporal": "AS" + "IA" + "Z9Y8X7W6V5U4T3S2", "slack": "xox" + "b-" + "123456789012-" + R[:24],
    "slack_app": "xa" + "pp-1-" + R, "google": "AI" + "za" + R[:35], "google_oauth": "ya" + "29." + R, "huggingface": "hf" + "_" + R[:34],
    "npm": "np" + "m_" + R[:36], "pypi": "py" + "pi-" + R, "digitalocean": "do" + "p_v1_" + H + H[:24],
    "sendgrid": "S" + "G." + R[:22] + "." + R, "twilio": "S" + "K" + H[:32], "telegram": "123456789" + ":" + R[:35], "groq": "gs" + "k_" + R,
    "shopify": "shp" + "at_" + H[:32], "jwt": "ey" + "J" + R[:20] + "." + R[:30] + "." + R[:30],
}
CAMPOS = {
    "json": ('{"api_key": "%s"}', R), "json_escapado": ('{\\"password\\": \\"%s\\"}', R), "entorno": ("AWS_SECRET_ACCESS_KEY=%s", R),
    "exportado": ("export DB_PASSWORD='%s'", "frase con espacios"), "cabecera": ("Authorization: Bearer %s", R),
    "basica": ("Authorization: Basic %s", R[:24] + "=="), "url": ("postgres://ana:%s@db.local/x", "Tr3sTr1st"), "azure": ("AccountName=x;AccountKey=%s==;", R),
    "firma": ("https://x.test/a?sig=%s&b=1", R), "orden": ("curl --token %s", R), "bearer": ("-H 'Bearer %s'", R),
    "contraseña": ("contraseña: %s", "Gato!2024"),
}
CASOS = [pytest.param(f"antes {v} después", v, id=k) for k, v in VALORES.items()]
CASOS += [pytest.param(f % v, v, id=k) for k, (f, v) in CAMPOS.items()]


@pytest.mark.parametrize(("texto", "valor"), CASOS)
def test_se_tapa_en_todos_los_filtros(texto, valor):
    for salida in (sanitize(texto), redact_secrets(texto)[0], mask_all(texto)):
        assert valor not in salida and valor[-8:] not in salida
        assert "oculto" in salida


@pytest.mark.parametrize("corte", [False, True])
def test_la_clave_privada_se_tapa_entera(corte):
    cuerpo = "\n".join(R + str(i) for i in range(6))
    t = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + cuerpo + ("" if corte else "\n-----END OPENSSH " + "PRIVATE KEY-----\nfin")
    for salida in (sanitize(t), redact_secrets(t)[0]):
        assert R not in salida
        assert corte or salida.endswith("fin")


@pytest.mark.parametrize("texto", [
    "La sesión usó 1500 tokens y el tope es de 4096.", "prompt_tokens: 512, max_tokens=4096", "Palabras clave: inteligencia, memoria y contexto",
    "El módulo skill-creator y la tarea task-runner-de-prueba", "Reunión a las 10:30 con https://example.com/a?b=1&page=2",
    "def suma(a, b):\n    return a + b", "commit 405e3ce1b2c3d4e5f60718293a4b5c6d7e8f90123", "El secreto está en la masa",
    "token = os.environ.get('MI_TOKEN')", "Basic information about the project", "http://localhost:8000/ruta",
])
def test_el_texto_normal_no_cambia(texto, monkeypatch):
    from app.security import credentials
    monkeypatch.setattr(credentials, "_LIVE", set())          # las credenciales que otras pruebas hayan usado en este proceso
    assert redact_secrets(texto) == (texto, 0)


def test_un_texto_grande_no_se_atasca():
    t0 = time.perf_counter()
    for t in ("a" * 200_000, "-----BEGIN PRIVATE KEY-----" * 2000, "token" * 40_000, "://a:" * 40_000, "password=" * 20_000):
        sanitize(t)
        redact_secrets(t)
    assert time.perf_counter() - t0 < 20
