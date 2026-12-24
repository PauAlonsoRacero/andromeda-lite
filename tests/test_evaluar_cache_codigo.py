"""La caché de eval.evaluar se invalida cuando cambia el código del agente evaluado (30-nov: evaluar-auto devolvió
resultados del 26-nov tras cambiar el harness)."""
from eval import evaluar as ev


def _arbol(tmp_path, contenido):
    a = tmp_path / "backend" / "app" / "agent"
    a.mkdir(parents=True, exist_ok=True)
    (a / "loop.py").write_text(contenido, encoding="utf-8")
    return tmp_path


def test_huella_cambia_si_cambia_el_harness(tmp_path):
    h1 = ev.huella_codigo(_arbol(tmp_path, "x = 1\n"))
    h2 = ev.huella_codigo(_arbol(tmp_path, "x = 2\n"))
    assert h1 != h2


def test_huella_estable_e_ignora_pycache(tmp_path):
    r = _arbol(tmp_path, "x = 1\n")
    h1 = ev.huella_codigo(r)
    pc = r / "backend" / "app" / "agent" / "__pycache__"
    pc.mkdir()
    (pc / "loop.cpython-314.py").write_text("basura", encoding="utf-8")
    assert ev.huella_codigo(r) == h1


def test_la_clave_incluye_el_codigo(monkeypatch):
    plan = {"modo": "rapido"}
    ficha = {"digest": "abc"}
    monkeypatch.setattr(ev, "huella_codigo", lambda raiz=None: "A")
    k1 = ev.clave_modelo(plan, ficha, parametros={})
    monkeypatch.setattr(ev, "huella_codigo", lambda raiz=None: "B")
    assert ev.clave_modelo(plan, ficha, parametros={}) != k1
