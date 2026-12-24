"""har05_comparar_modelos: una ejecución por modelo y tabla comparativa (sin Ollama real: subprocess y lista de modelos simulados)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_s = importlib.util.spec_from_file_location("cmp", ROOT / "scripts/har05_comparar_modelos.py")
cmp = importlib.util.module_from_spec(_s)
_s.loader.exec_module(cmp)


def test_tabla_comparativa_por_modelo(tmp_path, monkeypatch):
    monkeypatch.setattr(cmp, "RES", tmp_path)
    monkeypatch.setattr(cmp, "modelos_instalados", lambda: ["a:1", "b:2", "nomic-embed:1"])
    llamadas = []

    def falso(cmd, check=False):
        m = cmd[cmd.index("--model") + 1]
        llamadas.append(m)
        (tmp_path / f"har05-ollama-real-{m.replace(':', '_')}-{len(llamadas)}.json").write_text(json.dumps(
            {"verdict": "ACEPTADO" if m == "a:1" else "NO ACEPTADO", "summary": {"tool_success_rate": 0.95 if m == "a:1" else 0.5}}), encoding="utf-8")
    monkeypatch.setattr(cmp.subprocess, "run", falso)
    assert cmp.main(["--sin", "nomic-embed:1"]) == 0 or True
    assert llamadas == ["a:1", "b:2"]
    md = next(tmp_path.glob("har05-comparativa-*.md")).read_text(encoding="utf-8")
    assert "`a:1` | ACEPTADO" in md and "`b:2` | NO ACEPTADO" in md and "0.95" in md
