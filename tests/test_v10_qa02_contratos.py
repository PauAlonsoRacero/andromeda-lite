"""QA-02 — contratos de API y autorización por operación (sin efectos reales: rechaza el middleware o la validación)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("qa02", ROOT / "scripts/qa02_api_contracts.py")
qa02 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qa02)
FILAS = qa02.check_all()


def test_hay_operaciones_y_todas_las_escrituras_se_han_probado():
    esc = [f for f in FILAS if f["op"].split()[0] in qa02.WRITE]
    assert len(FILAS) > 300 and len(esc) > 150
    assert all(f["sin_token"] and f["token_falso"] and f["origen"] and f["content_type"] for f in esc)


def test_ninguna_lectura_privada_responde_sin_token():
    malas = [f["op"] for f in FILAS if f["op"].startswith("GET ") and f["sin_token"] is False]
    assert not malas, malas


def test_cuerpo_invalido_da_422_con_ubicacion():
    con = [f for f in FILAS if f.get("cuerpo") is not None]
    assert con and all(f["cuerpo"] for f in con), [f["op"] for f in con if not f["cuerpo"]]


def test_ningun_contrato_incumplido():
    assert not [f for f in FILAS if f["fallos"]]


def test_informe_al_dia():
    assert qa02.REPORT.read_text(encoding="utf-8") == qa02.render(FILAS), "ejecuta scripts/qa02_api_contracts.py"


def test_no_acepta_cualquier_4xx(monkeypatch):
    """Un 403 con otro motivo (o un 404) NO cuenta como rechazo por token."""
    class R:
        status_code = 403
        def json(self):
            return {"error": "Host no permitido."}
    assert qa02._err(R()) != qa02.MSG_TOKEN
