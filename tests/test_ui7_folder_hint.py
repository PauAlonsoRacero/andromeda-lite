"""UI7-ACC: la pregunta «cómo te doy permiso» recibe el camino real (Dar acceso / Conectar carpeta) en vez de «no se puede»."""
from app.core import prompt_builder as pb


def _parts():
    return pb.PromptParts() if hasattr(pb, "PromptParts") else None


def test_pregunta_de_permiso_lleva_el_aviso():
    p = _parts()
    pb.add_folder_access_hint(p, "como te puedo dar los permisos para hacerlo? es una app en una carpeta de mi ordenador")
    assert "Dar acceso" in (p.notice or "") and "NO digas que es imposible" in p.notice
    q = _parts()
    pb.add_folder_access_hint(q, "como te puedo dar los permisos para hacerlo")      # el mensaje literal del diagnóstico 9
    assert q.notice


def test_mensajes_normales_no_llevan_aviso():
    p = _parts()
    pb.add_folder_access_hint(p, "Dame 10 ideas de proyectos para aprender Python")
    assert not p.notice


def test_ruta_local_no_dispara_busqueda_web():
    from app.core.web_search import needs_web_search
    assert not needs_web_search("no, tienes que mirar como está hecha esta app que está en esta carpeta en local: /Users/ana/Downloads/app")
    assert not needs_web_search(r"analiza C:\Proyectos\app ahora")
