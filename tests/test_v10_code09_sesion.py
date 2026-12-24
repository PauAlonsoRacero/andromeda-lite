"""CODE-09: menú de sesión — transcripción y bifurcación con secretos redactados, vistas, y que el estilo de salida no toque permisos."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.code import session_tools as st

KEY = "sk-ABCDEFGHIJKLMNOPQRSTUV123456"
MSGS = [
    {"id": "1", "role": "user", "content": f"usa mi clave {KEY} y mira /home/pau/proy/a.py"},
    {"id": "2", "role": "assistant", "content": "hecho", "metadata": {
        "thinking": "pienso: el token=abcdef123456 es válido",
        "agent_steps": [{"n": 1, "name": "run_command", "ok": True, "args": {"command": f"curl -H 'Authorization: Bearer {KEY}' x"}, "result": "ok"}],
        "agent_cp": 7}},
]


def test_redactar_mensajes_quita_secretos_en_contenido_razonamiento_y_pasos():
    out, n = st.redact_messages(MSGS)
    txt = repr(out)
    assert KEY not in txt and "abcdef123456" not in txt and "/home/pau" not in txt
    assert n >= 3 and out[0]["id"] == "1"
    assert MSGS[0]["content"].count(KEY) == 1                      # no muta la entrada


def test_transcripcion_normal_no_lleva_razonamiento_ni_herramientas():
    md = st.transcript("Mi sesión", MSGS, "normal")["markdown"]
    assert "hecho" in md and "run_command" not in md and "pienso" not in md and KEY not in md


def test_transcripcion_razonamiento_solo_si_el_modelo_lo_expuso():
    md = st.transcript("t", MSGS, "reasoning")["markdown"]
    assert "pienso" in md and "run_command" not in md
    sin = [{"role": "assistant", "content": "x"}]
    assert "razonamiento" not in st.transcript("t", sin, "reasoning")["markdown"].lower()


def test_transcripcion_detallada_con_herramientas_y_sin_secretos():
    r = st.transcript("t", MSGS, "detailed")
    assert "run_command" in r["markdown"] and KEY not in r["markdown"] and r["redacted"] >= 3
    assert r["filename"].endswith(".md") and "/" not in r["filename"]


def test_vista_desconocida_cae_a_normal():
    assert st.normalize_view("rarísima") == "normal" and st.normalize_view("detailed") == "detailed"


def test_el_estilo_de_salida_no_participa_en_permisos():
    base = Path(__file__).resolve().parents[1] / "backend" / "app"
    for rel in ("agent/permissions.py", "agent/permission_card.py", "agent/permission_matrix.py"):
        src = (base / rel).read_text(encoding="utf-8")
        assert not re.search(r"response_style|style_directive|output_style", src), rel


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    return create_app()


def test_http_redact_y_transcript(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        r = c.post("/api/code/session/redact", headers=h, json={"messages": MSGS}).json()
        assert KEY not in repr(r["messages"]) and r["redacted"] >= 3
        t = c.post("/api/code/session/transcript", headers=h, json={"title": "S", "messages": MSGS, "view": "detailed"}).json()
        assert KEY not in t["markdown"] and "run_command" in t["markdown"]
        assert c.post("/api/code/session/redact", headers=h, json={"messages": "no"}).status_code == 400
        assert c.post("/api/code/session/transcript", headers=h, json={"messages": [1, 2]}).status_code == 400
