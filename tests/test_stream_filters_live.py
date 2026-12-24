"""Streaming en vivo para los tres modos de herramientas (native, structured, text): lo visible según llega."""
import json

from app.agent.stream_filters import JsonMessageExtractor, cut_text_actions


def _feed(ex, s, n=3):
    return "".join(ex.feed(s[i:i + n]) for i in range(0, len(s), n))


def test_json_message_con_escapes_y_unicode_troceados():
    obj = {"message": 'Hola "mundo"\nlínea 2 — ñ é', "tool_calls": [{"name": "x", "arguments": {}}]}
    raw = json.dumps(obj)                                  # con \" \n \u...
    for n in (1, 2, 3, 5, 7, 50):
        assert _feed(JsonMessageExtractor(), raw, n) == obj["message"], n


def test_json_message_no_filtra_tool_calls_ni_antes_de_la_clave():
    ex = JsonMessageExtractor()
    assert ex.feed('{"tool_calls": [], ') == ""
    assert ex.feed('"message": "ok"') == "ok"
    assert ex.feed(', "tool_calls": [{"name": "a"}]}') == ""   # tras cerrar el valor no sale nada más


def test_json_message_clave_con_espacios():
    assert _feed(JsonMessageExtractor(), '{ "message" :   "hola" , "tool_calls": []}', 4) == "hola"


def test_text_corta_en_el_bloque_de_accion():
    assert cut_text_actions("Voy a crearlo.\n```andromeda:write path=\"a\"\nx\n```") == "Voy a crearlo."
    assert cut_text_actions("Voy a crearlo.\n```andro") == "Voy a crearlo.\n"      # apertura a medias: aún no se muestra
    assert cut_text_actions("sin acciones") == "sin acciones"
    assert cut_text_actions("texto `") == "texto "                                 # una comilla suelta espera al siguiente trozo
