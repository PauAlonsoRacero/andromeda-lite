"""F6: ningún modelo concreto escrito a mano como respaldo en las rutas."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1] / "backend" / "app" / "routes"


def test_rutas_sin_mistral_fijo_en_codigo():
    for nombre in ("mcp.py", "chat.py", "context.py"):
        for n, linea in enumerate((RAIZ / nombre).read_text(encoding="utf-8").splitlines(), 1):
            if "mistral:7b" in linea:
                assert linea.lstrip().startswith(("#", '"""', "Body:")), f"{nombre}:{n}: {linea}"
