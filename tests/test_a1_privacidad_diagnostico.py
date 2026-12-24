"""Lote A1 (auditoría 05/11): el registro de diagnóstico no guarda contenido del usuario salvo que se pida."""
from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import pytest

from app.observability import diagnostics as diag

ROOT = Path(__file__).resolve().parents[1]
MARCA = "MARCA-SECRETA-7731"


@pytest.fixture()
def registro(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(diag, "_enabled", True)
    diag.set_content_logging(False)
    diag.set_incognito(False)
    diag.clear()
    yield tmp_path / "logs" / "diagnostics.jsonl"
    diag.set_content_logging(False)
    diag.set_incognito(False)


def _texto(f: Path) -> str:
    diag.flush()                       # PERF-2: el escritor tiene búfer; se lee lo que llegaría al disco al final del turno
    return f.read_text(encoding="utf-8") if f.exists() else ""


def test_incognito_no_deja_el_contenido_en_el_archivo(registro):
    diag.set_incognito(True)
    diag.log("chat", "nuevo mensaje", detail=f"hola {MARCA}", private=True)
    assert MARCA not in _texto(registro)
    assert "contenido no registrado" in _texto(registro)


def test_incognito_gana_incluso_con_la_opcion_de_contenido(registro):
    diag.set_content_logging(True)
    diag.set_incognito(True)
    diag.log("chat", "x", detail=MARCA, private=True)
    assert MARCA not in _texto(registro)
    assert MARCA not in json.dumps(diag.get_events())


def test_sin_la_opcion_no_se_guardan_mensajes_completos(registro):
    diag.log("chat", "x", detail=f"[user]\n{MARCA}", private=True)
    assert MARCA not in _texto(registro)
    ev = diag.get_events()[-1]
    assert MARCA not in ev["detail"] and str(len(f"[user]\n{MARCA}")) in ev["detail"]      # sí quedan las longitudes


def test_con_la_opcion_explicita_se_guarda_el_contenido(registro):
    diag.set_content_logging(True)
    diag.log("chat", "x", detail=MARCA, private=True)
    assert MARCA in _texto(registro)


def test_el_detalle_no_privado_sigue_igual(registro):
    diag.log("sistema", "x", detail="error de red", private=False)
    assert "error de red" in _texto(registro)


def test_la_opcion_de_contenido_no_se_persiste_y_arranca_apagada(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_DIAGNOSTICS_CONTENT", raising=False)
    import importlib
    m = importlib.reload(diag)
    assert m.content_logging_enabled() is False
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS_CONTENT", "1")
    m = importlib.reload(diag)
    assert m.content_logging_enabled() is True
    monkeypatch.delenv("ANDROMEDA_DIAGNOSTICS_CONTENT")
    importlib.reload(diag)


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_archivo_0600_y_carpeta_0700(registro):
    diag.log("chat", "x", detail="a", private=False)
    diag.flush()
    assert stat.S_IMODE(registro.stat().st_mode) == 0o600
    assert stat.S_IMODE(registro.parent.stat().st_mode) == 0o700


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_la_rotacion_conserva_0600(registro, monkeypatch):
    monkeypatch.setattr(diag, "_MAX_FILE", 10)
    diag.log("chat", "uno", detail="a" * 50)
    diag.flush()
    diag.log("chat", "dos", detail="b")
    diag.flush()
    rotado = registro.parent / "diagnostics.1.jsonl"
    assert rotado.exists() and stat.S_IMODE(rotado.stat().st_mode) == 0o600


def test_borrar_registro_en_disco(registro):
    from app.routes import diagnostics as rd
    diag.log("chat", "x", detail="a")
    (registro.parent / "diagnostics.1.jsonl").write_text("{}\n")
    r = asyncio.run(rd.delete_log_files())
    datos = json.loads(r.body)
    assert datos["deleted"] == 2
    assert not list(registro.parent.glob("diagnostics*.jsonl"))


def test_el_estado_dice_si_se_guarda_contenido(registro):
    from app.routes import diagnostics as rd
    assert json.loads(asyncio.run(rd.get_state()).body)["content_logging"] is False
    diag.set_content_logging(True)
    assert json.loads(asyncio.run(rd.get_state()).body)["content_logging"] is True


def test_el_interruptor_de_contenido_por_api(registro):
    from app.routes import diagnostics as rd

    class R:
        async def json(self):
            return {"enabled": True, "content": True}
    asyncio.run(rd.set_state(R()))
    assert diag.content_logging_enabled() is True


def test_el_informe_sigue_siendo_util_sin_contenido(registro):
    diag.log("ollama", "petición a m", data={"mensajes": 3, "prompt_chars": 120}, detail=f"[user]\n{MARCA}", private=True)
    ev = diag.get_events()[-1]
    assert ev["data"]["mensajes"] == 3 and ev["data"]["prompt_chars"] == 120


# ── los llamadores con contenido del usuario están marcados ─────────────────
@pytest.mark.parametrize("ruta,fragmento", [
    ("backend/app/harness/chat_stream.py", 'for m in payload.get("messages", [])), private=True'),
    ("backend/app/observability/tracing.py", "duration_ms=ms, level=lvl, data=data, private=True"),
    ("backend/app/harness/query_loop.py", "dg.log(\"agente\", event, detail=detail, data=data, level=level, private=True)"),
    ("backend/app/harness/prompt_builder.py", "detail=prompt, level=\"success\", private=True"),
])
def test_llamadores_marcados_como_privados(ruta, fragmento):
    assert fragmento in (ROOT / ruta).read_text(encoding="utf-8")


def test_el_agente_en_incognito_no_deja_nada(registro):
    from app.agent.loop import AgentLoop
    bucle = AgentLoop.__new__(AgentLoop)
    bucle.incognito = False
    bucle._trace("→ MODELO", detail=f"[user]\n{MARCA}")
    assert MARCA not in _texto(registro)
    bucle.incognito = True
    bucle._trace("→ MODELO", detail=f"[user]\n{MARCA}")
    assert MARCA not in _texto(registro)


def test_las_rutas_de_chat_y_agente_activan_el_modo_incognito():
    for ruta in ("backend/app/routes/chat.py", "backend/app/routes/agent.py"):
        assert "set_incognito(" in (ROOT / ruta).read_text(encoding="utf-8"), ruta
