"""NEW-30 · desensibilización reversible: marcadores estables, mapa local cifrado por conversación, restauración local.

Pruebas simuladas con un proveedor remoto falso (sin red)."""
import asyncio
import json

import pytest

from app.core.netpolicy import policy as netpolicy
from app.providers import gate, pseudonym, sensitivity
from app.providers.base import Capabilities, ChatResult, ModelProvider

TEXTO = ("Hola, me llamo Ana Pérez. Mi correo es ana.perez@ejemplo.com y vivo en Calle Mayor 12, 28013 Madrid; "
         "teléfono +34 600 123 456. Escribe a ana.perez@ejemplo.com otra vez. Literal raro: [[EMAIL_1]].")
ORIGINALES = ("Ana Pérez", "ana.perez@ejemplo.com", "Calle Mayor 12", "600 123 456")


class Eco(ModelProvider):
    """Remoto falso: guarda lo recibido y responde con lo que diga `responde(mensajes)`."""
    id, kind, local, base_url = "nube", "openai_compat", False, "https://api.ejemplo.com"

    def __init__(self, responde=None, calls=None, trozos=None):
        self.enviado: list = []
        self.responde = responde or (lambda msgs: msgs[-1]["content"])
        self.calls = calls or []
        self.trozos = trozos

    async def chat(self, model, messages, **kw):
        self.enviado.append(json.loads(json.dumps(messages)))
        return ChatResult(content=self.responde(messages), tool_calls=[json.loads(json.dumps(c)) for c in self.calls])

    async def stream(self, model, messages, **kw):
        self.enviado.append(json.loads(json.dumps(messages)))
        for t in self.trozos or []:
            yield {"message": {"content": t}, "done": False}
        yield {"done": True}

    async def embed(self, model, texts):
        return [[0.0] for _ in texts]

    async def list_models(self):
        return []

    async def show(self, model):
        return Capabilities()

    async def health(self):
        return {"ok": True}


@pytest.fixture(autouse=True)
def _aislado(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    netpolicy.set_offline(False)
    netpolicy.clear()
    sensitivity.clear_decisions()
    yield
    netpolicy.set_offline(None)


def _plano(x) -> str:
    return json.dumps(x, ensure_ascii=False)


def test_ida_y_vuelta_sin_perdida_y_marcadores_estables():
    m = pseudonym.PseudonymMap()
    oculto = m.pseudonymize(TEXTO)
    assert not any(o in oculto for o in ORIGINALES)
    assert oculto.count(m.marker_for("ana.perez@ejemplo.com")) == 2           # mismo valor, mismo marcador
    assert m.restore(oculto) == TEXTO                                          # sin pérdida, incluido el literal [[EMAIL_1]]
    assert m.pseudonymize("ana.perez@ejemplo.com") == m.marker_for("ana.perez@ejemplo.com")


def test_el_proveedor_no_recibe_el_original_y_la_respuesta_se_restaura():
    f = Eco()
    with pseudonym.conversation_scope("chat-1"):
        r = asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": TEXTO}]))
    assert not any(o in _plano(f.enviado) for o in ORIGINALES)
    assert r.content == TEXTO                                                  # el eco vuelve con los valores reales


def test_marcadores_estables_en_la_misma_conversacion_y_aislados_entre_conversaciones():
    f = Eco()
    g = gate.GatedProvider(f)
    with pseudonym.conversation_scope("chat-A"):
        asyncio.run(g.chat("m", [{"role": "user", "content": "correo bea@ejemplo.com"}]))
        asyncio.run(g.chat("m", [{"role": "user", "content": "escribe a carlos@ejemplo.com y a bea@ejemplo.com"}]))
    a1, a2 = f.enviado[0][0]["content"], f.enviado[1][0]["content"]
    mk = a1.split()[-1]
    assert mk in a2 and a2.index(mk) > a2.index("y a")                       # bea mantiene su marcador; carlos recibe otro
    with pseudonym.conversation_scope("chat-B"):
        r = asyncio.run(gate.GatedProvider(Eco(responde=lambda m: mk)).chat("m", [{"role": "user", "content": "hola"}]))
    assert r.content == mk                                                     # el marcador de otra conversación no se resuelve


def test_marcador_en_argumento_de_herramienta_se_resuelve_al_destino_real():
    llamadas = [{"function": {"name": "send_email", "arguments": {"to": "[[ email_1 ]]", "body": "hola"}}}]
    f = Eco(responde=lambda m: "envío", calls=llamadas)
    with pseudonym.conversation_scope("chat-2"):
        r = asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": "manda hola a ana.perez@ejemplo.com"}]))
    assert r.tool_calls == [{"function": {"name": "send_email", "arguments": {"to": "ana.perez@ejemplo.com", "body": "hola"}}}]


def test_marcador_mal_usado_no_provoca_accion_sobre_otro_destino():
    llamadas = [{"function": {"name": "send_email", "arguments": {"to": "[[EMAIL_7]]"}}},
                {"function": {"name": "read_file", "arguments": {"path": "notas.md"}}}]
    f = Eco(responde=lambda m: "ok", calls=llamadas)
    with pseudonym.conversation_scope("chat-3"):
        r = asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": "manda hola a ana.perez@ejemplo.com"}]))
    assert [c["function"]["name"] for c in r.tool_calls] == ["read_file"]     # la llamada con un marcador desconocido no llega
    assert r.raw["pseudonym_rejected_calls"] == [{"name": "send_email", "reason": "unknown_marker"}]
    assert "ana.perez" not in _plano(r.raw)


def test_el_mapa_vive_cifrado_en_local_y_no_se_registra(tmp_path):
    with pseudonym.conversation_scope("chat-4"):
        asyncio.run(gate.GatedProvider(Eco()).chat("m", [{"role": "user", "content": TEXTO}]))
    archivos = list((tmp_path / "privacy").rglob("*"))
    datos = [p for p in archivos if p.is_file()]
    assert len(datos) == 1
    bruto = datos[0].read_bytes()
    assert not any(o.encode() in bruto for o in ORIGINALES) and b"EMAIL" not in bruto
    assert "chat-4" not in datos[0].name                                       # el nombre tampoco delata la conversación
    otro = pseudonym.PseudonymMap.load("chat-4")                               # se recupera en local
    assert otro.restore(otro.marker_for("ana.perez@ejemplo.com")) == "ana.perez@ejemplo.com"
    regs = _plano(sensitivity.decisions()) + _plano(netpolicy.log())
    assert not any(o in regs for o in ORIGINALES) and "[[" not in regs
    pseudonym.forget("chat-4")
    assert not [p for p in (tmp_path / "privacy").rglob("*") if p.is_file()]


def test_sin_conversacion_no_se_guarda_nada(tmp_path):
    r = asyncio.run(gate.GatedProvider(Eco()).chat("m", [{"role": "user", "content": TEXTO}]))
    assert r.content == TEXTO and not (tmp_path / "privacy").exists()


def test_stream_restaura_marcadores_partidos_entre_trozos():
    f = Eco(trozos=["Hola [[NA", "ME_1]], te escribo a [[EMA", "IL_1]] ya."])

    async def leer():
        with pseudonym.conversation_scope("chat-5"):
            g = gate.GatedProvider(f)
            return "".join([(e.get("message") or {}).get("content", "")
                            async for e in g.stream("m", [{"role": "user", "content": "me llamo Ana Pérez, ana@ejemplo.com"}])])
    assert asyncio.run(leer()) == "Hola Ana Pérez, te escribo a ana@ejemplo.com ya."
