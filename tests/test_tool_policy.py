"""§4.18-3 (F57) — política de llamadas: coerción local, un reintento con ejemplo, detección de bucles y límites duros."""
import asyncio

import pytest

from app.agent.coerce import coerce_args, example_for
from app.agent.loop import LOOP_N, AgentLoop, ModelReply
from app.agent.tools import ToolArgError, ToolContext, default_registry
from app.core.workspace import Workspace


def run(c):
    return asyncio.run(c)


def _params(name):
    return default_registry().get(name).parameters


# ── coerción ────────────────────────────────────────────────────────────────
def test_convierte_tipos_obvios_y_lo_anota():
    c = coerce_args("read_file", _params("read_file"), {"path": "a.py", "offset": "3", "limit": 10.0})
    assert c.args == {"path": "a.py", "offset": 3, "limit": 10} and any("offset" in n for n in c.notes)
    c = coerce_args("edit_file", _params("edit_file"), {"path": "a", "find": "x", "replace": "y", "all": "sí"})
    assert c.args["all"] is True


def test_acepta_sinonimos_documentados_sin_pisar_el_canonico():
    c = coerce_args("write_file", _params("write_file"), {"file_path": "a.txt", "text": "hola"})
    assert c.args == {"path": "a.txt", "content": "hola"}
    c = coerce_args("write_file", _params("write_file"), {"path": "buena.txt", "file_path": "mala.txt", "content": "x"})
    assert c.args["path"] == "buena.txt" and any("ignorado" in n for n in c.notes)


def test_normaliza_rutas_y_convierte_absolutas_del_proyecto(tmp_path):
    c = coerce_args("read_file", _params("read_file"), {"path": f"{tmp_path}/docs/a.md"}, root=tmp_path)
    assert c.args["path"] == "docs/a.md"
    assert coerce_args("read_file", _params("read_file"), {"path": ".\\docs\\a.md"}, root=tmp_path).args["path"] == "docs/a.md"
    # una absoluta FUERA del proyecto no se toca: la rechaza el espacio de trabajo
    assert coerce_args("read_file", _params("read_file"), {"path": "/etc/passwd"}, root=tmp_path).args["path"] == "/etc/passwd"


def test_no_toca_el_contenido_de_los_archivos():
    texto = "  línea con espacios  \n\n"
    assert coerce_args("write_file", _params("write_file"), {"path": "a", "content": texto}).args["content"] == texto


def test_ejemplo_valido_usa_los_obligatorios():
    assert example_for("edit_file", _params("edit_file")).startswith('edit_file {"path": "carpeta/archivo.txt", "find"')


def test_el_registro_corrige_antes_de_fallar_y_el_error_trae_ejemplo(tmp_path):
    reg, ws = default_registry(), Workspace(root=tmp_path)
    ctx = ToolContext(ws)
    reg.call("write_file", {"file_path": "n.txt", "text": "hola"}, ctx, "act")
    assert (tmp_path / "n.txt").read_text() == "hola"
    assert ctx.extra["coercions"][0]["tool"] == "write_file"
    with pytest.raises(ToolArgError, match=r"falta el argumento obligatorio «content».*Ejemplo válido: write_file \{"):
        reg.call("write_file", {"path": "x.txt"}, ctx, "act")
    with pytest.raises(ToolArgError, match="«limit» debe ser número entero"):
        reg.call("read_file", {"path": "n.txt", "limit": "muchas"}, ctx, "act")
    assert reg.call("read_file", {"path": f"{tmp_path}/n.txt"}, ctx, "act").endswith("hola")      # absoluta del proyecto


# ── bucle ───────────────────────────────────────────────────────────────────
def _loop(tmp_path, replies, **kw):
    it = iter(replies)
    vistos = []

    async def chat(messages, opts):
        vistos.append(messages)
        return next(it)
    ws = Workspace(root=tmp_path)
    return AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=kw.pop("max_rounds", 12), **kw), vistos


def call(name, **a):
    return ModelReply("", [{"name": name, "arguments": a}])


def test_la_misma_llamada_tres_veces_para_y_ofrece_volver_a_plan(tmp_path):
    loop, _ = _loop(tmp_path, [call("list_dir", path="")] * 5)
    loop._replanned = True                                  # 15.1: la única replanificación ya está gastada → parada inmediata
    r = run(loop.run([{"role": "user", "content": "lista"}]))
    assert r.stop_reason == "loop" and r.hit_limit and LOOP_N == 3
    assert "modo Plan" in r.text and any(e["type"] == "stopped" and e["reason"] == "loop" for e in r.events)
    assert sum(1 for e in r.events if e["type"] == "tool") == LOOP_N - 1            # la 3.ª ni se ejecuta


def test_llamadas_distintas_no_cuentan_como_bucle(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    loop, _ = _loop(tmp_path, [call("read_file", path="a.txt"), call("list_dir", path=""), call("read_file", path="a.txt", offset=1),
                               ModelReply("listo")])
    assert run(loop.run([{"role": "user", "content": "hola"}])).text == "listo"


def test_un_solo_reintento_tras_argumentos_incorrectos(tmp_path):
    # 1.er fallo: el modelo recibe el ejemplo y puede corregir
    loop, vistos = _loop(tmp_path, [call("write_file", path="a.txt"), call("write_file", path="a.txt", content="ok"), ModelReply("hecho")])
    r = run(loop.run([{"role": "user", "content": "crea a.txt"}]))
    assert r.text == "hecho" and (tmp_path / "a.txt").read_text() == "ok"
    err = next(m["content"] for m in vistos[1] if m.get("role") == "tool")
    assert "Ejemplo válido: write_file" in err
    # 2.º fallo seguido: se para
    loop, _ = _loop(tmp_path, [call("write_file", path="b.txt"), call("write_file", path="c.txt"), ModelReply("no debería llegar")])
    loop._replanned = True                                  # 15.1 gastada
    r = run(loop.run([{"role": "user", "content": "crea b"}]))
    assert r.stop_reason == "tool_errors" and "write_file" in r.text
    # 15.1: con la replanificación disponible, el 2.º fallo seguido da UNA oportunidad de cambiar de enfoque
    loop, _ = _loop(tmp_path, [call("write_file", path="d.txt"), call("write_file", path="e.txt"), ModelReply("cambié de enfoque")])
    r = run(loop.run([{"role": "user", "content": "crea d"}]))
    assert r.text == "cambié de enfoque" and any(e["type"] == "replanned" for e in r.events)


def test_coercion_se_anota_como_evento(tmp_path):
    (tmp_path / "a.txt").write_text("x\ny\n")
    loop, _ = _loop(tmp_path, [call("read_file", path="a.txt", offset="2"), ModelReply("ok")])
    r = run(loop.run([{"role": "user", "content": "lee"}]))
    assert any(e["type"] == "coerced" and e["name"] == "read_file" for e in r.events)


def test_limite_de_tokens_y_de_tiempo(tmp_path):
    usage = {"prompt_eval_count": 600, "eval_count": 50}
    loop, _ = _loop(tmp_path, [ModelReply("", [{"name": "list_dir", "arguments": {"path": f"d{i}"}}], usage) for i in range(6)],
                    max_tokens=1000)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "tokens" and r.rounds == 2
    loop, _ = _loop(tmp_path, [call("list_dir", path="a"), call("list_dir", path="b")], max_seconds=0.0001)
    import time
    time.sleep(0.01)
    assert run(loop.run([{"role": "user", "content": "x"}])).stop_reason == "time"


def test_limite_de_rondas_informa_el_motivo(tmp_path):
    loop, _ = _loop(tmp_path, [call("list_dir", path=f"d{i}") for i in range(10)], max_rounds=3)
    r = run(loop.run([{"role": "user", "content": "x"}]))
    assert r.stop_reason == "rounds" and r.hit_limit
