"""DOC-02: la guía de usuario (docs/guia) sale de la guía interna: mismos textos, una página por tarea, sin desfase y con enlaces válidos."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_docs  # noqa: E402
import gen_guide_docs as gg  # noqa: E402


def test_una_pagina_por_tarea_y_por_idioma():
    for lang in gg.LANGS:
        for k in gg.tareas():
            assert (ROOT / "docs/guia" / lang / f"{k['id']}.md").exists(), (lang, k["id"])
    assert len(gg.tareas()) >= 10


def test_las_paginas_coinciden_con_la_guia_interna():
    assert gg.main(["--check"]) == 0, "ejecuta: python scripts/gen_guide_docs.py"


def test_los_textos_son_los_de_la_app():
    for lang in gg.LANGS:
        tx = gg.textos(lang)
        for k in gg.tareas():
            p = (ROOT / "docs/guia" / lang / f"{k['id']}.md").read_text(encoding="utf-8")
            for suf in ("_t", "_d", "_l"):
                assert tx[k["id"] + suf] in p, (lang, k["id"], suf)
            assert (not k["prompt"]) or tx[k["id"] + "_p"] in p


def test_las_paginas_solo_prometen_lo_que_la_guia_marca_como_probable():
    """Las tareas sin ejemplo de un clic no llevan bloque de ejemplo."""
    for k in gg.tareas():
        p = (ROOT / "docs/guia/es" / f"{k['id']}.md").read_text(encoding="utf-8")
        assert ("```text" in p) == bool(k["prompt"])


def test_enlaces_de_la_guia_validos():
    arch = sorted((ROOT / "docs/guia").rglob("*.md"))
    assert check_docs.comprobar_enlaces(ROOT, arch) == []
