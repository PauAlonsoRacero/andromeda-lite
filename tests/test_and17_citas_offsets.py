"""AND-17 — chunks con doc_id, versión y offsets; las citas apuntan al fragmento correcto."""
from app.core import project_rag as pr
from app.core.rag_tool import DocIndex

TEXTO = ("# Intro\nPrimera línea de introducción.\nSegunda línea.\n\n# Garantía\nLa garantía cubre dos años de uso normal.\n"
         "No cubre golpes.\n\n# Envíos\nLos envíos tardan cinco días laborables.\n")


def test_los_offsets_reproducen_el_fragmento():
    for c in pr.split_chunks("doc.md", TEXTO):
        assert c.char_start >= 0 and TEXTO[c.char_start:c.char_end] == c.text
        assert c.doc_id.startswith("doc-") and len(c.version) == 12


def test_offsets_con_saltos_windows_y_unicode():
    t = "# Título\r\nñandú corre\r\notra línea\r\n"
    for c in pr.split_chunks("w.md", t):
        assert t[c.char_start:c.char_end].replace("\r\n", "\n") == c.text


def test_version_cambia_con_el_contenido_y_doc_id_no():
    a = pr.split_chunks("x.md", TEXTO)[0]
    b = pr.split_chunks("x.md", TEXTO + "añadido\n")[0]
    assert a.doc_id == b.doc_id and a.version != b.version
    assert pr.split_chunks("y.md", TEXTO)[0].doc_id != a.doc_id


def test_cita_apunta_al_fragmento_correcto_y_sin_respuesta_no_cita():
    idx = DocIndex(pr.split_chunks("doc.md", TEXTO))
    h = idx.search("garantía años de uso")[0]
    assert TEXTO[h.char_start:h.char_end].startswith("# Garantía") and "dos años" in h.extracto
    d = h.as_cited_dict()
    assert {"doc_id", "version", "char_start", "char_end", "line_start", "line_end"} <= set(d)
    assert set(h.as_dict()) == {"id", "titulo", "ruta", "score", "extracto"}          # el contrato anterior no cambia
    assert idx.search("criptomonedas cuánticas xyzzy") == []


def test_documento_revocado_deja_de_citarse():
    cs = [c for c in pr.split_chunks("doc.md", TEXTO)]
    sin = [c for c in cs if c.path != "doc.md"]
    assert DocIndex(sin).search("garantía") == []
