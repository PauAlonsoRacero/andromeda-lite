"""AND-13 — límites en tokens, archivo persistente de read_tool_result, errores largos recuperables, campos relevantes."""
import json
import os
import time

import pytest

from app.agent.tools import ToolContext, ToolError, default_registry
from app.core.workspace import Workspace
from app.mcp import spill
from app.mcp.executor import ERROR_INLINE_CHARS, MCPExecutor

SECRET = "sk-" + "a1b2c3d4e5f6g7h8i9j0"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_SPILL_RAW", raising=False)
    monkeypatch.delenv("ANDROMEDA_ARCHIVE_PERSIST", raising=False)
    return tmp_path


def _ctx(tmp_path):
    return ToolContext(Workspace(root=tmp_path, versions=False))


def test_limite_en_tokens_derivado_de_la_ventana(ws):
    a, b = spill.limit_tokens_for("x:8b", 8192), spill.limit_tokens_for("x:8b", 65536)
    assert spill.MIN_TOKENS <= a < b <= spill.MAX_TOKENS          # crece con la ventana detectada, acotado
    assert spill.limit_tokens_for("x:8b", None) >= spill.MIN_TOKENS    # sin ventana: banda del modelo


def test_el_criterio_es_en_tokens_no_en_caracteres(ws):
    texto = "palabra " * 400                                         # 3 200 car. ≈ 800 tokens
    assert spill.maybe_spill(texto, "t", 100, limit_tokens=2000) == (texto, None)      # cabe en tokens aunque supere 100 car.
    out, rel = spill.maybe_spill(texto, "t", 100000, limit_tokens=500)
    assert rel and (ws / rel).exists() and "Salida grande" in out


def test_campos_relevantes_json_y_log(ws):
    j = json.dumps({"status": "ok", "total": 9000, "items": list(range(5000)), "token": "x"})
    out, rel = spill.maybe_spill(j, "api", 100)
    assert "Campos relevantes" in out and "status=" in out and "items[5000]" in out
    log = "\n".join(["ok"] * 500 + ["Traceback: boom"] + ["ok"] * 500)
    out2, _ = spill.maybe_spill(log, "bash", 100)
    assert "Campos relevantes" in out2 and "Traceback" in out2


def test_artefacto_persistente_sin_secretos_y_purgable(ws):
    got = spill.store_artifact(f"hola api_key = {SECRET}\n" * 50, "resultado")
    assert got
    aid, rel = got
    cuerpo = spill.read_artifact(aid)
    assert cuerpo and SECRET not in cuerpo and "[oculto:" in cuerpo
    assert spill.read_artifact("../../etc/passwd") is None and spill.read_artifact("no-existe") is None
    f = ws / rel
    old = time.time() - 30 * 86400
    os.utime(f, (old, old))
    assert spill.purge(f.parent) >= 1 and not f.exists()          # purga por edad como el desbordamiento


def test_read_tool_result_lee_el_artifact_id_en_otro_trabajo(ws):
    reg, ctx = default_registry(), _ctx(ws)
    (ws / "g.txt").write_text("".join(f"linea {i:05d}\n" for i in range(3000)))
    out = reg.call("read_file", {"path": "g.txt", "limit": 3000}, ctx)
    aid = next(iter(ctx.extra["result_artifacts"].values()))
    assert 'id="r1"' in out and aid in out
    nuevo = _ctx(ws)                                               # otro trabajo: la memoria de r1 ya no existe
    assert not nuevo.extra.get("result_archive")
    trozo = reg.call("read_tool_result", {"id": aid, "offset": 20000, "limit": 500}, nuevo)
    assert "quedan" in trozo and len(trozo) > 400
    with pytest.raises(ToolError):
        reg.call("read_tool_result", {"id": "zz-00000000"}, nuevo)


def test_sin_sitio_en_memoria_sigue_recuperable_por_artifact_id(ws, monkeypatch):
    import app.agent.tools as T
    monkeypatch.setattr(T, "ARCHIVE_MAX_CHARS", 10)
    reg, ctx = default_registry(), _ctx(ws)
    (ws / "g.txt").write_text("y" * 30000)
    out = reg.call("read_file", {"path": "g.txt"}, ctx)
    assert "read_tool_result(id=\"resultado-" in out
    aid = out.split('read_tool_result(id="')[1].split('"')[0]
    assert reg.call("read_tool_result", {"id": aid, "limit": 100}, ctx).count("y") >= 90 and "offset=100" in reg.call("read_tool_result", {"id": aid, "limit": 100}, ctx)


def test_persistencia_apagable(ws, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ARCHIVE_PERSIST", "0")
    reg, ctx = default_registry(), _ctx(ws)
    (ws / "g.txt").write_text("z" * 30000)
    reg.call("read_file", {"path": "g.txt"}, ctx)
    assert not ctx.extra.get("result_artifacts") and not (ws / ".andromeda").exists()


def test_error_largo_se_desborda_y_es_recuperable_sin_secretos(ws):
    err = ("fallo en paso\n" * 400) + f"api_key = {SECRET}\n" + "ultima-linea-unica\n"
    txt, rel = MCPExecutor._error_for_model(err, "mi_tool")
    assert rel and len(txt) < ERROR_INLINE_CHARS + 400 and SECRET not in txt
    guardado = (ws / rel).read_text()
    assert "ultima-linea-unica" in guardado and SECRET not in guardado       # el original (redactado) sigue accesible
    aid = rel.rsplit("/", 1)[-1][:-4]
    assert spill.read_artifact(aid) == guardado and aid in txt
    corto, r2 = MCPExecutor._error_for_model("boom", "t")
    assert (corto, r2) == ("boom", None)
