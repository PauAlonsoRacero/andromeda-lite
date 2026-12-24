"""HAR-02 — informe de composición del contexto por capa: comparable, sin recortes silenciosos."""
from pathlib import Path

from app.context import report

ROOT = Path(__file__).resolve().parents[1]
CAS = {"num_ctx": 8192, "bloques": [
    {"bloque": "sistema", "usado": 300, "presupuesto": 327},
    {"bloque": "memoria", "usado": 410, "presupuesto": 409, "recortado": True},
    {"bloque": "historial", "usado": 1200, "presupuesto": 1966}]}


def test_mismas_capas_y_orden_siempre():
    a = report.build(CAS, model="m1", num_ctx=8192, tools_text="")
    b = report.build({}, model="m2", num_ctx=32768, tools_text="")
    assert [x["layer"] for x in a["layers"]] == list(report.LAYERS) == [x["layer"] for x in b["layers"]]
    assert set(a) == set(b)


def test_recorte_visible_no_silencioso():
    r = report.build(CAS, num_ctx=8192, tools_text="")
    assert r["trimmed"] == ["memoria"]
    assert next(x for x in r["layers"] if x["layer"] == "memoria")["trimmed"] is True


def test_suma_reserva_y_libre_cuadran():
    r = report.build(CAS, num_ctx=8192, tools_text="")
    assert r["used"] == 1910
    assert r["used"] + r["reserve"] + r["free"] == 8192


def test_herramientas_cuentan_aunque_vayan_por_el_ejecutor():
    report.note_tools_text("x " * 2000)
    r = report.build(CAS, num_ctx=8192)
    h = next(x for x in r["layers"] if x["layer"] == "herramientas")
    assert h["tokens"] > 0 and h["external"] is True
    report.note_tools_text("")


def test_chat_meta_incluye_el_informe_y_el_ejecutor_lo_apunta():
    chat = (ROOT / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert 'meta["context"]["report"]' in chat
    ex = (ROOT / "backend/app/execution/mcp_executor.py").read_text(encoding="utf-8")
    assert "note_tools_text" in ex


def test_la_interfaz_pinta_capas_y_avisa_del_recorte():
    src = (ROOT / "frontend/src/components/ContextMeter.jsx").read_text(encoding="utf-8")
    assert "report" in src and "ctx.trimmed" in src and "ctx.layer." in src
