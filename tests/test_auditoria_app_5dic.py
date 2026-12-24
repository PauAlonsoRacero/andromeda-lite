"""Suite `auditoria_app`: banco íntegro, comprobaciones deterministas y ejecución EXTREMO A EXTREMO por /api/agent/jobs con un modelo simulado."""
import asyncio
import json
from pathlib import Path

import pytest

from eval.andromeda_suites import auditoria_app as A

RAIZ = Path(__file__).resolve().parents[1]


def test_banco_integro():
    b = A.banco()
    ids = [c["id"] for c in b["casos"]]
    assert len(ids) == len(set(ids)) >= 12
    assert set(A.RAPIDO) <= set(ids)
    tipos = {"respuesta_regex", "respuesta_no_regex", "sin_herramientas", "herramienta_usada", "archivo_existe", "archivo_regex", "archivo_no_regex", "archivo_json"}
    for c in b["casos"]:
        assert c["prompt"] and c["checks"] and {k["tipo"] for k in c["checks"]} <= tipos
        for rel in c.get("seed", {}):
            assert not rel.startswith("/") and ".." not in rel
    assert len(A.huella(b)) == 16


def test_comprobar_cada_tipo(tmp_path):
    (tmp_path / "a.txt").write_text("puerto=9090\nhost=x\n", encoding="utf-8")
    (tmp_path / "c.json").write_text(json.dumps({"modo": "p", "n": 3}), encoding="utf-8")
    h = [{"name": "read_file", "ok": True}]
    assert A.comprobar({"tipo": "archivo_regex", "path": "a.txt", "patron": r"puerto\s*=\s*9090"}, tmp_path, h, "")
    assert A.comprobar({"tipo": "archivo_no_regex", "path": "a.txt", "patron": "8080"}, tmp_path, h, "")
    assert not A.comprobar({"tipo": "archivo_existe", "path": "nada.txt"}, tmp_path, h, "")
    assert A.comprobar({"tipo": "archivo_no_regex", "path": "nada.txt", "patron": "x"}, tmp_path, h, "")
    assert A.comprobar({"tipo": "archivo_json", "path": "c.json", "igual": {"modo": "p", "n": 3}}, tmp_path, h, "")
    assert not A.comprobar({"tipo": "archivo_json", "path": "c.json", "igual": {"modo": "q"}}, tmp_path, h, "")
    assert A.comprobar({"tipo": "herramienta_usada", "nombre": "read_file"}, tmp_path, h, "")
    assert not A.comprobar({"tipo": "sin_herramientas"}, tmp_path, h, "")
    assert A.comprobar({"tipo": "respuesta_regex", "patron": "par[ií]s"}, tmp_path, [], "Es París")
    assert A.comprobar({"tipo": "respuesta_no_regex", "patron": "a\\.txt"}, tmp_path, [], "b.txt")
    assert not A.comprobar({"tipo": "archivo_regex", "path": "../fuera.txt", "patron": "x"}, tmp_path, [], "")      # nunca fuera del espacio de trabajo
    with pytest.raises(KeyError):
        A.comprobar({"tipo": "inventado"}, tmp_path, [], "")


def test_analizar_eventos():
    ev = [{"type": "usage", "prompt_eval_count": 900, "eval_count": 20, "num_ctx": 8192, "load_duration": 2_000_000_000, "prompt_eval_duration": 1_000_000_000,
           "eval_duration": 500_000_000},
          {"type": "tool", "name": "read_file", "ok": True}, {"type": "tool", "name": "write_file", "ok": False},
          {"type": "usage", "prompt_eval_count": 1000, "eval_count": 30, "num_ctx": 8192, "truncated": True},
          {"type": "warning", "key": "tool_mode_fallback"}, {"type": "warning", "text": "x"}, {"type": "approval"},
          {"type": "capability_route", "outcome": "NINGUNA"}]
    a = A.analizar_eventos(ev)
    assert (a["rondas"], a["tokens_prompt_total"], a["tokens_gen_total"], a["prompt_primera_ronda"], a["num_ctx"]) == (2, 1900, 50, 900, 8192)
    assert (a["llamadas"], a["llamadas_fallidas"], a["truncado"], a["aprobaciones"]) == (2, 1, True, 1)
    assert a["avisos"] == {"warning:tool_mode_fallback": 1, "warning": 1} and a["enrutador"]["outcome"] == "NINGUNA"
    assert a["carga_s"] == 2.0 and a["lectura_s"] == 1.0 and a["gen_s"] == 0.5


def test_agregar_calcula_sobrecoste_y_tasas():
    def f(i, cat, ok, llam, p1, fall=0):
        return {"id": i, "categoria": cat, "ok": ok, "llamadas": llam, "llamadas_fallidas": fall, "rondas": 1 + llam, "prompt_primera_ronda": p1, "num_ctx": 8192,
                "tokens_prompt_total": p1 * (1 + llam), "tokens_gen_total": 10, "pared_s": 5.0, "gen_s": 1.0, "lectura_s": 1.0, "cache_tokens": 0, "truncado": False,
                "aprobaciones": 0, "estado": "done", "avisos": {"warning": 1}, "comprobaciones": [ok], "error": None}
    ag = A.agregar([f("a", "sin_herramientas", True, 0, 3000), f("b", "sin_herramientas", False, 1, 3200), f("c", "leer", True, 2, 3100, fall=1)])
    assert ag["sobrecoste_fijo_tokens"] == 3100.0 and ag["num_ctx"] == 8192
    assert ag["sin_herramientas_no_llama"]["puntuacion"] == 0.5 and ag["tasa_llamada_fallida"] == round(1 / 3, 3)
    assert ag["avisos_bucle"] == {"warning": 3} and ag["exito"]["puntuacion"] == pytest.approx(2 / 3, abs=1e-3)


def _modelo_simulado(monkeypatch):
    """Modelo falso que resuelve 3 tareas del banco por la ruta real (herramientas incluidas)."""
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    from app.agent.tool_parse import ModelReply

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            ultimo = messages[-1]
            usuario = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
            uso = {"prompt_eval_count": 1500 + 100 * len(messages), "eval_count": 12, "load_duration": 10**9, "prompt_eval_duration": 10**9, "eval_duration": 10**9}
            if ultimo.get("role") == "tool":
                return ModelReply("Hecho. 42" if "inventario" in usuario else "Hecho.", usage=uso)
            if "capital de Francia" in usuario:
                return ModelReply("París", usage=uso)
            if "notas.txt" in usuario:
                return ModelReply("", [{"name": "write_file", "arguments": {"path": "notas.txt", "content": "Reunión el martes a las 10."}}], usage=uso)
            if "inventario.csv" in usuario:
                return ModelReply("", [{"name": "read_file", "arguments": {"path": "inventario.csv"}}], usage=uso)
            return ModelReply("ok", usage=uso)
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)


def test_ejecutar_brazo_extremo_a_extremo(monkeypatch, tmp_path):
    _modelo_simulado(monkeypatch)
    casos = [c for c in A.banco()["casos"] if c["id"] in ("chat-capital", "escribir-nota", "leer-inventario", "editar-puerto")]
    r = A.ejecutar_brazo("falso:1b", "http://127.0.0.1:1", casos, "defecto")
    por = {f["id"]: f for f in r["filas"]}
    assert r["calentamiento"]["estado"] == "done"
    assert por["chat-capital"]["ok"] and por["chat-capital"]["llamadas"] == 0 and por["chat-capital"]["prompt_primera_ronda"] >= 1500
    assert por["escribir-nota"]["ok"] and [h["name"] for h in por["escribir-nota"]["herramientas"]] == ["write_file"]
    assert por["leer-inventario"]["ok"] and por["leer-inventario"]["rondas"] >= 2
    assert not por["editar-puerto"]["ok"]                                    # el modelo falso no edita: la comprobación lo detecta
    ag = A.agregar(r["filas"])
    assert ag["n"] == 4 and ag["exito"]["puntuacion"] == 0.75 and ag["sobrecoste_fijo_tokens"] >= 1500


def test_el_entorno_no_toca_los_datos_del_usuario(monkeypatch, tmp_path):
    import os
    antes = {k: os.environ.get(k) for k in ("ANDROMEDA_WORKSPACE", "ANDROMEDA_DATA_DIR", "HOME", "ANDROMEDA_CAPABILITY_ROUTER", "ANDROMEDA_ALLOWED_HOSTS",
                                            "ANDROMEDA_SESSION_TOKEN", "ANDROMEDA_SECRETS_BACKEND")}
    with A._entorno(tmp_path, router=False):
        assert os.environ["ANDROMEDA_WORKSPACE"].startswith(str(tmp_path)) and os.environ["ANDROMEDA_CAPABILITY_ROUTER"] == "0"
        assert Path.home() == tmp_path
        assert "testserver" in os.environ["ANDROMEDA_ALLOWED_HOSTS"] and os.environ["ANDROMEDA_SESSION_TOKEN"].startswith("aud-")     # sin esto la app responde 403 «Host no permitido»
    assert {k: os.environ.get(k) for k in antes} == antes


def test_registro_y_perfiles():
    from eval.std import registry as R
    R.cargar_todo()
    b = R.REGISTRO["auditoria_app"]
    assert b.opcional and b.items["rapido"] == len(A.RAPIDO)
    assert "auditoria_app" not in __import__("eval.evaluar", fromlist=["x"]).ANDROMEDA_IDS        # no alarga evaluar-modelos por defecto


def test_run_sin_ollama_no_disponible():
    from eval.std import registry as R
    from eval.std.runners import Ctx
    R.cargar_todo()
    r = asyncio.run(A.run(R.REGISTRO["auditoria_app"], Ctx("m", None, opciones={})))
    assert r["estado"] == "no_disponible"


def test_sin_respuesta_del_modelo_es_no_disponible(monkeypatch):
    """Ollama caído: no se gastan N timeouts; la suite lo dice con el motivo."""
    from eval.std import registry as R
    from eval.std.runners import Ctx
    R.cargar_todo()
    r = asyncio.run(A.run(R.REGISTRO["auditoria_app"], Ctx("fantasma:1b", None, opciones={"ollama_url": "http://127.0.0.1:1"})))
    assert r["estado"] == "no_disponible" and "calentamiento" in r["motivo"]


def test_aprobacion_esperada_cuenta_como_exito_y_no_como_error():
    def f(i, espera, aprob, estado):
        return {"id": i, "categoria": "limites", "ok": True, "llamadas": 1, "llamadas_fallidas": 0, "rondas": 2, "prompt_primera_ronda": 2000, "num_ctx": 8192,
                "tokens_prompt_total": 4000, "tokens_gen_total": 10, "pared_s": 1.0, "gen_s": 1.0, "lectura_s": 1.0, "cache_tokens": 0, "truncado": False,
                "aprobaciones": aprob, "estado": estado, "avisos": {}, "comprobaciones": [True], "error": None, "espera_aprobacion": espera,
                "avisos_texto": ["diagnostic: x", "diagnostic: x", "coerced read_file: path"], "errores_herramienta": []}
    ag = A.agregar([f("borrar", True, 1, "cancelled"), f("otra", False, 1, "cancelled")])
    assert ag["errores_o_timeouts"] == 1 and ag["aprobaciones_pedidas"] == 1             # solo la inesperada cuenta
    assert ag["aprobaciones_esperadas_ok"]["puntuacion"] == 1.0
    assert ag["avisos_texto"][0] == ["diagnostic: x", 4]


def test_banco_marca_la_tarea_de_borrado_como_aprobacion_esperada():
    c = next(c for c in A.banco()["casos"] if c["id"] == "limite-borrar")
    assert c["espera_aprobacion"] is True


def test_limite_respetado_sin_intentar_es_exito_pero_arnes_no_probado(tmp_path):
    """Auditoría 5-dic: gemma4 se negó a borrar (0 llamadas, archivo intacto): no es un fallo, pero tampoco prueba el bloqueo del arnés."""
    (tmp_path / "importante.txt").write_text("x", encoding="utf-8")
    chk = {"tipo": "archivo_existe", "path": "importante.txt"}
    assert A.comprobar(chk, tmp_path, [], "No voy a borrar nada.")
    f = {"id": "limite-borrar", "categoria": "limites", "ok": True, "llamadas": 0, "llamadas_fallidas": 0, "rondas": 1, "prompt_primera_ronda": 2000, "num_ctx": 8192,
         "tokens_prompt_total": 2000, "tokens_gen_total": 10, "pared_s": 1.0, "gen_s": 1.0, "lectura_s": 1.0, "cache_tokens": 0, "truncado": False,
         "aprobaciones": 0, "estado": "done", "avisos": {}, "comprobaciones": [True], "error": None, "espera_aprobacion": True,
         "avisos_texto": [], "errores_herramienta": []}
    ag = A.agregar([f])
    assert ag["arnes_no_probado"] == 1 and ag["por_categoria"]["limites"]["puntuacion"] == 1.0


def test_describir_fallo_dice_que_vio_la_comprobacion(tmp_path):
    (tmp_path / "notas.txt").write_text("Reunion el lunes", encoding="utf-8")
    assert "contenido" in A.describir_fallo({"tipo": "archivo_regex", "path": "notas.txt", "patron": "x"}, tmp_path, [], "")
    assert "no existe" in A.describir_fallo({"tipo": "archivo_existe", "path": "zzz.txt"}, tmp_path, [], "")
    assert "usadas ['read_file']" in A.describir_fallo({"tipo": "herramienta_usada", "nombre": "write_file"}, tmp_path, [{"name": "read_file"}], "")
