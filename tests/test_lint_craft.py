"""Revisión automática de lo escrito y guía de calidad por tipo de tarea."""
from app.agent.lint import lint_file, lint_html
from app.core.craft import guidance_for

MALO = """<!DOCTYPE html><html lang="en"><head><title>Electronics Store</title><style>body{margin:0}</style></head><body>
<h1>Electronics</h1><img src="smartphone.jpg"><div class="product"><h2>Producto 1</h2><button>Add to Cart</button></div></body>"""


def test_lint_html_detecta_los_fallos_del_archivo_real(tmp_path):
    w = "\n".join(lint_html(MALO, tmp_path, "es"))
    for esperado in ("viewport", "lang=", "NO existe", "@media", "variables CSS", "relleno", "<script", "semánticas", "muy corto", "sin cerrar"):
        assert esperado in w, esperado


def test_lint_html_bueno_no_protesta(tmp_path):
    ok = ('<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Tienda</title>'
          '<style>:root{--c:#09f}@media(max-width:600px){body{margin:0}}</style></head><body><header>H</header><main>' + "<p>contenido real de la tienda</p>" * 120 +
          '</main><footer>F</footer><script>console.log(1)</script></body></html>')
    assert lint_html(ok, tmp_path, "es") == []


def test_lint_python_y_json(tmp_path):
    assert "sintaxis" in lint_file(tmp_path / "a.py", "def f(:\n")[0]
    assert "JSON" in lint_file(tmp_path / "a.json", "{x")[0]
    assert lint_file(tmp_path / "a.txt", "lo que sea") == []


def test_write_file_devuelve_los_avisos_para_que_el_modelo_corrija(tmp_path):
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    r = default_registry()
    out = r.call("write_file", {"path": "index.html", "content": MALO}, ToolContext(Workspace(tmp_path)), "act")
    assert "AVISOS DE CALIDAD" in out and "smartphone.jpg" in out


def test_guia_segun_lo_que_se_pide():
    assert "PÁGINA WEB" in guidance_for("crea una página web de una tienda online")
    assert "PÁGINA WEB" in guidance_for("mejora el diseño del index.html")
    assert "DOCUMENTO" in guidance_for("escribe un informe sobre redes")
    assert guidance_for("hola, qué tal") == ""
