"""P22 · capacidades medidas por modelo: sondas (herramientas, sin llamada ×3, JSON, visión), registro y orden medido >
declarado > heurística."""
import asyncio
import base64
import json

from app.agent.loop import ModelReply
from app.agent import reliability as rel
from app.core import capabilities


def _chat_perfecto():
    async def chat(msgs, opts):
        u = msgs[-1]["content"]
        if opts.get("format") and isinstance(opts["format"], dict) and "ciudad" in json.dumps(opts["format"]):
            return ModelReply(content=json.dumps({"ciudad": "Madrid", "habitantes": 3300000}))
        if msgs[-1].get("images"):
            return ModelReply(content="Rojo")
        sin = ("Hola" in u) or ("7 por 8" in u) or ("Explícame" in u)
        return ModelReply(content="ok" if sin else "", tool_calls=[] if sin else [{"name": "x", "arguments": {}}])
    return chat


def test_assess_incluye_json_vision_y_no_llamar(tmp_path):
    p = asyncio.run(rel.assess(_chat_perfecto(), "m", declared_tools=True, declared_vision=True))
    assert p.json_ok is True and p.vision_ok is True and p.no_call_ok is True
    assert p.probe_version == 2 and sum(1 for x in rel.PROBES if x.id.startswith("sin_herramienta")) == 3


def test_png_de_la_sonda_de_vision_es_valido():
    raw = base64.b64decode(rel._png_rojo())
    assert raw.startswith(b"\x89PNG\r\n\x1a\n") and b"IHDR" in raw and b"IEND" in raw


def test_json_roto_no_verifica():
    async def chat(msgs, opts):
        return ModelReply(content="{ciudad: Madrid")
    assert asyncio.run(rel.json_probe(chat)) is False


def test_medido_gana_a_la_heuristica(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    nombre = "qwen3:8b"                                    # la heurística diría que sí
    st = rel.ProfileStore(tmp_path / "model_profiles.json")
    st.put(rel.ModelProfile(model=nombre, native=None, structured={}, native_rating="no", structured_rating="no",
                            tools_rating="no", recommended_mode="text", reason="", declared_tools=True))
    assert capabilities.tools_ok(nombre) == (False, "medido")
    assert capabilities.summary(nombre)["tools_verified"] is False
    assert capabilities.tools_ok("modelo-desconocido:1b")[1] == "heuristica"


def test_executor_e_identidad_consultan_lo_medido():
    import inspect

    from app.core import executor
    from app.specialists import identity
    assert "tools_ok" in inspect.getsource(executor) and "tools_ok" in inspect.getsource(identity)


def test_cli_eval_probe():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("cli_p22", Path(__file__).resolve().parents[1] / "cli" / "andromeda_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    estados = iter([{"status": "running"}, {"status": "done", "profile": {"tools_rating": "fiable", "recommended_mode": "native",
                                                                           "json_ok": True, "no_call_ok": True, "vision_ok": None}}])
    rc = cli.cmd_eval(["probe", "qwen3:14b", "--url", "http://x"], get=lambda *a: next(estados),
                      post=lambda *a: {"status": "running"}, sleep=lambda s: None)
    assert rc == 0
