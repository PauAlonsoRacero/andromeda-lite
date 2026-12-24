"""C3: en chat.py, models.py y detector.py ningún `except Exception: pass` queda mudo."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1] / "backend" / "app"
ARCHIVOS = ["routes/chat.py", "routes/models.py", "hardware/detector.py"]


def test_sin_except_exception_pass():
    pat = re.compile(r"except Exception:\s*\n\s*pass\b")
    malos = [a for a in ARCHIVOS if pat.search((RAIZ / a).read_text(encoding="utf-8"))]
    assert malos == []
