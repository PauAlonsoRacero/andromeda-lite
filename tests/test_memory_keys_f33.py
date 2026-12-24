"""F33 — las claves de memoria ya no dependen de un «slug» recortado del texto."""
import json

import pytest

from app.memory import extractor, structure
from app.memory.profile import MemoryProfile


@pytest.fixture
def perfil(tmp_path):
    return MemoryProfile(tmp_path / "profile.json")


def test_dos_textos_que_difieren_despues_del_caracter_48_no_se_pisan(perfil):
    comun = "me gusta mucho viajar por todo el mundo en tren durante "
    a, b = comun + "el verano", comun + "el invierno"
    assert a[:48] == b[:48]
    perfil.upsert_fact(extractor.topic_key("gustos", a), a)
    perfil.upsert_fact(extractor.topic_key("gustos", b), b)
    assert sorted(perfil.get()["facts"].values()) == sorted([a, b])        # antes: sólo quedaba uno


def test_texto_en_ruso_no_genera_la_clave_vacia(perfil):
    k = extractor.topic_key("gustos", "Мне нравится шахматы")
    assert k.startswith("gustos:") and len(k) > len("gustos:") and not k.endswith(":")
    k2 = extractor.topic_key("gustos", "Мне нравится плавание")
    assert k != k2                                                        # antes: ambos «gustos:» y se pisaban


def test_acentos_y_enye_no_se_convierten_en_guiones():
    assert extractor.topic_key("gustos", "Me gusta el piñón") != extractor.topic_key("gustos", "Me gusta el pi-n")
    assert extractor.topic_key("gustos", "Me gusta el piñón") != extractor.topic_key("gustos", "Me gusta el pión")


def test_la_clave_es_estable_e_ignora_mayusculas_espacios_y_puntuacion_final():
    k = structure.fact_key("nota", "Vivo en Badalona")
    assert k == structure.fact_key("nota", "  vivo   en BADALONA. ")
    assert k != structure.fact_key("nota", "vivo en Barcelona")
    assert k == structure.fact_key("nota", "Vivo en Badalona")           # determinista entre ejecuciones


def test_claves_antiguas_del_mismo_texto_se_sustituyen_no_se_duplican(perfil):
    perfil.upsert_fact("gustos:me-gusta-el-azul", "Me gusta el azul")       # clave de 1.1.x
    perfil.upsert_fact(extractor.topic_key("gustos", "Me gusta el azul"), "Me gusta el azul")
    assert list(perfil.get()["facts"].values()) == ["Me gusta el azul"]


def test_replace_file_es_atomico_un_fallo_no_pierde_nada(perfil, monkeypatch):
    for t in ("Marc es mi hermano mayor", "Vive en Girona", "Estudia Medicina"):
        perfil.upsert_fact(structure.fact_key("persona:marc", t), t)
    antes = dict(perfil.get()["facts"])

    def falla(self, data, *, strict=False):
        raise OSError("disco lleno")
    monkeypatch.setattr(MemoryProfile, "_write", falla)
    with pytest.raises(OSError):
        structure.replace_file(perfil, "personas", "persona:marc", ["otra cosa", "y otra"])
    monkeypatch.undo()
    assert perfil.get()["facts"] == antes                                   # antes: borrado a medias


def test_replace_file_escribe_una_sola_vez(perfil, monkeypatch):
    for t in ("uno uno", "dos dos", "tres tres"):
        perfil.upsert_fact(structure.fact_key("persona:marc", t), t)
    n = []
    real = MemoryProfile._write
    monkeypatch.setattr(MemoryProfile, "_write", lambda self, data, **k: (n.append(1), real(self, data, **k))[1])
    structure.replace_file(perfil, "personas", "persona:marc", ["nuevo uno", "nuevo dos", "nuevo tres", "nuevo cuatro"])
    assert len(n) == 1                                                      # antes: 3 borrados + 4 inserciones = 7 escrituras
    assert sorted(perfil.get()["facts"].values()) == ["nuevo cuatro", "nuevo dos", "nuevo tres", "nuevo uno"]


def test_replace_file_con_lineas_en_otros_alfabetos(perfil):
    structure.replace_file(perfil, "temas", "gustos", ["Мне нравится шахматы", "我喜欢游泳", "أحب القراءة"])
    assert len(perfil.get()["facts"]) == 3                                  # antes: dos chinos distintos sí, ruso/árabe colisionaban
    json.dumps(perfil.get())
