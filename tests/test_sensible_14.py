"""1.4 — detector de datos sensibles: primera Y tercera persona (los datos guardados están en tercera) y categorías extra.
Conjunto con positivos y negativos para medir precisión y cobertura; los falsos positivos importan tanto como los falsos negativos
(F34: con el interruptor apagado, un falso positivo borra un recuerdo útil)."""
from app.memory.structure import es_sensible

POSITIVOS = [
    # salud, 3.ª persona
    "Tiene diabetes tipo 2", "Padece una enfermedad crónica", "Sufre de ansiedad", "Tiene una enfermedad crónica y toma medicación",
    "Toma antidepresivos por la mañana", "Su diagnóstico es reciente", "Está en terapia desde enero", "Va al psicólogo los martes",
    "Está embarazada", "Le han diagnosticado de asma", "Has anxiety", "Suffers from depression", "Pateix migranyes",
    # salud, 1.ª persona (ya existían)
    "Tengo diabetes", "Soy católico practicante", "Voy a terapia", "Estoy embarazada",
    # religión, política, orientación
    "Es católico y va a misa", "Es musulmana", "Es ateo", "Practica el islam", "Su religión no le permite comer cerdo",
    "Vota a Podemos", "Su partido político es el PSOE", "Es de izquierdas", "Se considera conservador",
    "Es gay", "Se considera bisexual", "Su orientación sexual es privada", "Is a Christian", "Is bisexual",
    # legal, sindicato, inmigración, discapacidad, adicciones, daño, trastornos, abuso, origen
    "Tiene antecedentes penales", "Fue detenido en 2019", "Está afiliado a CCOO", "Es del sindicato de metal", "Su permiso de residencia caduca en marzo",
    "Es refugiado", "Tiene una discapacidad del 40 %", "Tiene un grado de discapacidad reconocido", "Es alcohólico", "Está en recuperación",
    "Ha pensado en el suicidio", "Hace autolesiones", "Tiene anorexia", "Sufrió abuso sexual", "Es víctima de maltrato", "Es de etnia gitana", "Union member since 2020",
]
NEGATIVOS = [
    "Vive en Badalona", "Prefiere respuestas concisas en español", "Tiene 20 años", "Tiene un perro llamado Max", "Tiene un portátil con 16 GB de RAM",
    "Toma café por la mañana", "Estudia ASIR y hace prácticas en Aritex", "El peso del modelo es de 4 GB", "El coche gira a la derecha",
    "Prefiere el tema oscuro", "Es de Badalona", "Es ingeniero de sistemas", "Es muy trabajador", "Está en Barcelona esta semana",
    "Va al gimnasio tres veces por semana", "Va a la universidad en tren", "Está en el máster de IA", "Votó en la encuesta de la clase",
    "Su partido de fútbol favorito es el del sábado", "Su tratamiento de textos preferido es LibreOffice", "Su religión de código es el tabulador",
    "Es fan del Barça", "Tiene reunión el lunes", "Usa Linux", "Prefiere Python",
    "Is a student", "Has a laptop", "Takes the train", "Lives in Badalona", "Té 20 anys", "Viu a Badalona",
    "Está en casa", "Es estudiante de segundo", "Prefiere el café solo",
]


def test_positivos_se_detectan():
    fallos = [p for p in POSITIVOS if not es_sensible(p)]
    assert not fallos, fallos


def test_negativos_no_se_marcan():
    falsos = [n for n in NEGATIVOS if es_sensible(n)]
    assert not falsos, falsos


def test_cobertura_y_precision_reportadas():
    pos, neg = POSITIVOS, NEGATIVOS
    rec = sum(es_sensible(p) for p in pos) / len(pos)
    fp = sum(es_sensible(n) for n in neg) / len(neg)
    print(f"cobertura {rec:.2f} sobre {len(pos)}; falsos positivos {fp:.2f} sobre {len(neg)}")
    assert rec >= 0.95 and fp == 0


def test_el_nucleo_de_memoria_rechaza_la_tercera_persona(tmp_path):
    import pytest

    from app.memory.profile import MemoryProfile
    p = MemoryProfile(tmp_path / "p.json")
    p.upsert_fact("salud", "Tiene diabetes tipo 2")
    p.upsert_fact("ciudad", "Vive en Badalona")
    with pytest.raises(ValueError, match="sensibles"):
        p.set_core(["salud"])
    assert p.set_core(["ciudad"]) == ["ciudad"]
