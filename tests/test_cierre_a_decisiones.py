"""Cierre 9-dic · (4) decisiones: write_file nuevo en «ask» (flag estricto), `run --json` (compat legacy), índice de código off, SSRF sin cambios."""
import io
import json
import sys
from pathlib import Path

import pytest

from app.agent.permissions import PermissionEngine
from app.agent.tools import default_registry
from app.core.workspace import Workspace

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "cli"))
import andromeda_cli as cli  # noqa: E402


def _eng(tmp_path, mode="ask"):
    root = tmp_path / "ws"
    root.mkdir(exist_ok=True)
    return PermissionEngine(default_registry(), Workspace(root=root.resolve()), mode=mode)


def test_archivo_nuevo_en_ask_se_permite_por_defecto(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_ASK_STRICT_WRITES", raising=False)
    e = _eng(tmp_path)
    assert e.decide("write_file", {"path": "notas.md", "content": "x"}).action == "allow"


def test_modo_estricto_pide_aprobacion_tambien_para_crear(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ASK_STRICT_WRITES", "1")
    e = _eng(tmp_path)
    d = e.decide("write_file", {"path": "notas.md", "content": "x"})
    assert d.action == "ask" and "ASK_STRICT_WRITES" in d.reason


def test_estricto_no_afecta_a_accept_edits_ni_endurece_nada_mas(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ASK_STRICT_WRITES", "1")
    assert _eng(tmp_path, "accept_edits").decide("write_file", {"path": "n.md", "content": "x"}).action == "allow"   # ese modo existe para esto
    e = _eng(tmp_path)
    (e.ws.root / "existe.md").write_text("a")
    assert e.decide("write_file", {"path": "existe.md", "content": "x"}).action == "ask"


def test_indice_de_codigo_off_por_defecto(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_CODE_INDEX", raising=False)
    from app.agent.tools import ToolRegistry
    from app.agent import code_tools
    reg = ToolRegistry()
    code_tools.maybe_register_index_tools(reg)
    assert not any(n in reg.names() for n in ("buscar_simbolo", "referencias", "llamadores", "esquema_archivo"))


def _run(argv, eventos, texto="a medias"):
    def get(url, timeout=0):
        if url.endswith("/api/health"):
            return {"status": "ok"}
        if "/api/agent/jobs/" in url:
            return {"status": "done", "events": eventos, "next": len(eventos), "result": {"text": texto}}
        return {}

    def post(url, body=None, timeout=0):
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {}
    out = io.StringIO()
    code = cli.cmd_run(argv, get=get, post=post, out=out, sleep=lambda s: None)
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


def test_run_json_tope_es_error_por_defecto(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_RUN_LEGACY_LIMIT", raising=False)
    code, d = _run(["x", "--model", "m", "--max-turns", "3", "--json"], [{"type": "stopped", "reason": "rounds"}])
    assert code == 3 and d["is_error"] is True and d["subtype"] == "error_max_turns"


def test_run_json_legacy_flag_devuelve_la_forma_anterior(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_RUN_LEGACY_LIMIT", "1")
    code, d = _run(["x", "--model", "m", "--max-turns", "3", "--json"], [{"type": "stopped", "reason": "rounds"}])
    assert code == 3 and d["is_error"] is False and d["subtype"] == "success" and d["stop_reason"] == "rounds"


def test_legacy_no_relaja_las_denegaciones(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_RUN_LEGACY_LIMIT", "1")
    code, d = _run(["x", "--model", "m", "--json"], [{"type": "stopped", "reason": "denials"}])
    assert d["is_error"] is True and d["subtype"] == "error_denials"


def test_ssrf_loopback_sigue_bloqueado():
    import asyncio

    from app.core import safe_fetch as sf
    with pytest.raises(sf.FetchBlocked):
        asyncio.run(sf.validar_url("http://127.0.0.1:8080/x"))
