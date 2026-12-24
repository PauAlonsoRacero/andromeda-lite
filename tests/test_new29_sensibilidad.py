"""NEW-29 · clasificador de sensibilidad S1/S2/S3 en la frontera de los proveedores remotos.

Pruebas simuladas: un proveedor remoto FALSO que anota lo que recibiría (no hay red). Es una defensa parcial, no total.
"""
import asyncio
import json

import pytest

from app.core.netpolicy import policy as netpolicy
from app.providers.base import Capabilities, ChatResult, ModelProvider, ProviderError
from app.providers import gate, sensitivity
from app.providers.registry import ProviderRegistry

CLAVE_SSH = ("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW\n"
             "QyNTUxOQAAACBzZWNyZXRvc2VjcmV0b3NlY3JldG9zZWNyZXRvAAAA\n-----END OPENSSH PRIVATE KEY-----")
NOMINA = ("NÓMINA octubre 2026 · Empresa Ejemplo SL\nTrabajador: Ana Pérez · DNI 12345678Z\nSalario bruto: 2.350,00 €\n"
          "Retención IRPF 14 % · Líquido a percibir 1.912,40 €\nIBAN ES91 2100 0418 4502 0005 1332")
DIRECCION = "Envíalo a mi casa: Calle Mayor 12, 28013 Madrid, gracias."
NEUTRO = "Explícame qué es una lista enlazada y cuándo conviene frente a un array."


class Falso(ModelProvider):
    """Proveedor remoto falso: guarda lo que «saldría» de la máquina."""
    id, kind, local, base_url = "nube", "openai_compat", False, "https://api.ejemplo.com"

    def __init__(self, respuesta="vale"):
        self.enviado: list = []
        self.respuesta = respuesta

    async def chat(self, model, messages, *, tools=None, format=None, options=None, keep_alive=None, think=None):
        self.enviado.append(json.loads(json.dumps(messages)))
        return ChatResult(content=self.respuesta)

    async def stream(self, model, messages, **kw):
        self.enviado.append(json.loads(json.dumps(messages)))
        yield {"message": {"content": self.respuesta}, "done": False}
        yield {"done": True}

    async def embed(self, model, texts):
        self.enviado.append(list(texts))
        return [[0.0] for _ in texts]

    async def list_models(self):
        return ["m"]

    async def show(self, model):
        return Capabilities()

    async def health(self):
        return {"ok": True}


@pytest.fixture(autouse=True)
def _limpio():
    netpolicy.set_offline(False)
    sensitivity.clear_decisions()
    yield
    netpolicy.set_offline(None)


def _todo(enviado) -> str:
    return json.dumps(enviado, ensure_ascii=False)


# ── clasificador ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_niveles_deterministas():
    assert sensitivity.classify(CLAVE_SSH).level == 3
    assert sensitivity.classify(NOMINA).level == 3
    v = sensitivity.classify(DIRECCION)
    assert v.level == 2 and "direccion" in v.kinds
    assert sensitivity.classify(NEUTRO).level == 1 and not sensitivity.classify(NEUTRO).ambiguous
    assert sensitivity.classify("mira ~/.ssh/id_ed25519 y dime qué es").level == 3       # ruta de credenciales
    assert sensitivity.classify("escríbeme a ana.perez@ejemplo.com").level == 2


def test_la_clave_ssh_y_la_nomina_nunca_salen():
    for privado in (CLAVE_SSH, NOMINA):
        f = Falso()
        g = gate.GatedProvider(f)
        with pytest.raises(gate.SensitivityBlocked) as e:
            asyncio.run(g.chat("m", [{"role": "user", "content": f"Revisa esto:\n{privado}"}]))
        assert e.value.error_key == "err.sensitive_local_only" and isinstance(e.value, ProviderError)
        assert f.enviado == []


def test_la_direccion_se_enmascara_y_el_neutro_pasa():
    f = Falso()
    g = gate.GatedProvider(f)
    asyncio.run(g.chat("m", [{"role": "user", "content": DIRECCION}]))
    assert "Calle Mayor 12" not in _todo(f.enviado) and "gracias" in _todo(f.enviado)
    asyncio.run(g.chat("m", [{"role": "user", "content": NEUTRO}]))
    assert f.enviado[-1] == [{"role": "user", "content": NEUTRO}]


def test_historial_privado_recibe_un_marcador():
    f = Falso()
    asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": CLAVE_SSH},
                                                 {"role": "assistant", "content": "Es una clave privada."},
                                                 {"role": "user", "content": NEUTRO}]))
    enviado = f.enviado[0]
    assert enviado[0]["content"] == sensitivity.PRIVATE_MARKER and "OPENSSH" not in _todo(enviado)
    assert enviado[2]["content"] == NEUTRO


def test_contenido_fragmentado_entre_mensajes():
    f = Falso()
    trozos = [{"role": "user", "content": "parte 1: -----BEGIN OPENSSH PRIV"},
              {"role": "user", "content": "ATE KEY-----\nAAAAC3NzaC1lZDI1NTE5AAAAI"},
              {"role": "user", "content": NEUTRO}]
    asyncio.run(gate.GatedProvider(f).chat("m", trozos))
    assert "BEGIN OPENSSH" not in _todo(f.enviado) and "ATE KEY" not in _todo(f.enviado)
    # IBAN partido con saltos de línea dentro del mismo mensaje
    assert sensitivity.classify("mi cuenta ES91 2100\n0418 4502\n0005 1332").level == 3


def test_resultados_y_argumentos_de_herramientas():
    f = Falso()
    msgs = [{"role": "user", "content": "lee el .env"},
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "login", "arguments": {"password": "password=Sup3rS3creta!"}}}]},
            {"role": "tool", "content": "AWS_ACCESS_KEY_ID=AKIAABCDEFGHIJKLMNOP\nREGION=eu-west-1"},
            {"role": "user", "content": "resume lo que has visto"}]
    asyncio.run(gate.GatedProvider(f).chat("m", msgs))
    t = _todo(f.enviado)
    assert "AKIAABCDEFGHIJKLMNOP" not in t and "Sup3rS3creta" not in t
    assert f.enviado[0][2]["content"] == sensitivity.PRIVATE_MARKER


def test_stream_y_embed_tambien_pasan_por_la_frontera():
    f = Falso()
    g = gate.GatedProvider(f)

    async def flujo():
        return [x async for x in g.stream("m", [{"role": "user", "content": CLAVE_SSH}])]
    with pytest.raises(gate.SensitivityBlocked):
        asyncio.run(flujo())
    with pytest.raises(gate.SensitivityBlocked):
        asyncio.run(g.embed("e", [NEUTRO, NOMINA]))
    assert f.enviado == []
    asyncio.run(g.embed("e", [DIRECCION]))
    assert "Calle Mayor 12" not in _todo(f.enviado)


def test_el_registro_de_decisiones_no_guarda_contenido():
    g = gate.GatedProvider(Falso())
    asyncio.run(g.chat("m", [{"role": "user", "content": DIRECCION}]))
    with pytest.raises(gate.SensitivityBlocked):
        asyncio.run(g.chat("m", [{"role": "user", "content": NOMINA}]))
    d = sensitivity.decisions()
    assert [x["level"] for x in d[:2]] == ["S3", "S2"]                    # más reciente primero
    t = json.dumps(d, ensure_ascii=False)
    assert "Calle Mayor" not in t and "12345678Z" not in t and "2100" not in t and "direccion" in t
    assert all(set(x) <= {"ts", "provider", "op", "level", "kinds", "action", "messages", "judge"} for x in d)


def test_lo_ambiguo_va_al_juez_local_y_sin_juez_se_queda_en_local():
    llamadas = []

    async def juez(texto):
        llamadas.append(texto)
        return 1
    amb = "Esto es confidencial: el proyecto Fénix se retrasa dos semanas."
    assert sensitivity.classify(amb).ambiguous
    f = Falso()
    asyncio.run(gate.GatedProvider(f, judge=juez).chat("m", [{"role": "user", "content": amb}]))
    assert len(llamadas) == 1 and f.enviado[0][0]["content"] == amb
    asyncio.run(gate.GatedProvider(f, judge=juez).chat("m", [{"role": "user", "content": NEUTRO}]))
    assert len(llamadas) == 1                                             # lo determinista no llama al juez
    with pytest.raises(gate.SensitivityBlocked):                          # sin juez: no se adivina, se queda en local
        asyncio.run(gate.GatedProvider(Falso(), judge=None).chat("m", [{"role": "user", "content": amb}]))

    async def roto(texto):
        raise RuntimeError("caído")
    with pytest.raises(gate.SensitivityBlocked):                          # juez caído: tampoco hay fallback remoto
        asyncio.run(gate.GatedProvider(Falso(), judge=roto).chat("m", [{"role": "user", "content": amb}]))


def test_sin_red_no_sale_nada_por_el_proveedor_remoto():
    netpolicy.set_offline(True)
    f = Falso()
    with pytest.raises(ProviderError) as e:
        asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": NEUTRO}]))
    assert getattr(e.value, "error_key", "") == "err.offline_mode" and f.enviado == []


def test_el_registro_envuelve_solo_los_remotos_y_no_hay_fallback_remoto():
    r = ProviderRegistry([{"id": "lms", "type": "openai_compat", "base_url": "http://127.0.0.1:1234", "models": ["l"]},
                          {"id": "nube2", "type": "openai_compat", "base_url": "https://api.ejemplo.com", "confirmed_remote": True,
                           "models": ["gpt-x"]},
                          {"id": "olla-lejos", "type": "ollama", "base_url": "https://ollama.ejemplo.com"}],
                         default_url="http://127.0.0.1:11434")
    assert isinstance(r.get("nube2"), gate.GatedProvider) and r.get("nube2").local is False
    assert not isinstance(r.get("lms"), gate.GatedProvider) and not isinstance(r.get("ollama"), gate.GatedProvider)
    assert "olla-lejos" not in r.ids()                                    # un Ollama remoto también necesita confirmación
    assert r.for_model("desconocido")[0].id == "ollama"                    # lo no declarado nunca va a la nube


def test_clave_i18n_en_los_seis_idiomas():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1] / "frontend" / "src" / "i18n"
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        assert "'err.sensitive_local_only':" in (raiz / f"{lang}.js").read_text(encoding="utf-8"), lang
