"""Cableado de N4-010 (escáner de plugins acotado) y N41-006 (slash ambiguo avisa, no elige en silencio)."""
import json

from app.core.slash_commands import apply_to_messages
from app.routes.plugins import _escanea
from app.skills import scanner


def test_escanea_no_lee_enteros_los_archivos_grandes(tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "grande.md").write_bytes(b"a" * (scanner.MAX_SCAN_BYTES + 10))
    (tmp_path / "ok.md").write_text("hola", encoding="utf-8")
    r = _escanea(tmp_path)
    assert r["scan_status"] == "incomplete" and "skills/grande.md" in r["unreviewed"]


def test_escanea_plugin_limpio_es_completo(tmp_path):
    (tmp_path / "a.md").write_text("texto normal", encoding="utf-8")
    assert _escanea(tmp_path)["scan_status"] == "complete"


class _Reg:
    def resolve_detail(self, text):
        return {"skill": None, "rest": text, "ambiguous": ["p1:x", "p2:x"]}

    def resolve(self, text):
        return None, text


def test_slash_ambiguo_avisa_y_no_activa_ninguna_skill():
    msgs = [{"role": "user", "content": "/x haz algo"}]
    out, info = apply_to_messages(msgs, _Reg())
    assert info == {"name": "x", "source": "skill_ambiguous", "ambiguous": ["p1:x", "p2:x"]}
    assert "p1:x" in out[0]["content"] and "p2:x" in out[0]["content"] and "Skill activa" not in out[0]["content"]
    assert msgs[0]["content"] == "/x haz algo"            # la lista original no se modifica
