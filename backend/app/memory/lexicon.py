"""memory/lexicon.py — conceptos de dominio es/ca/en para la búsqueda por palabras (MEM-LEX, 30-nov).

Problema medido: con vocabulario distinto entre pregunta y recuerdo («Quin ordinador tinc?» frente a «Tinc un portàtil…») ni BM25
ni el respaldo por palabras encuentran nada, y con nomic-embed-text el coseno de una pregunta corta tampoco siempre llega a
`SEMANTIC_ONLY_MIN`. LongMemEval (Wu et al., ICLR 2025) mide que expandir las CLAVES/consultas con términos del hecho sube el
recall; aquí se hace sin modelo y en las dos direcciones: cada palabra de un grupo se marca con una etiqueta de concepto (`qx07`)
y pregunta y recuerdo casan si comparten etiqueta.

Reglas para no inventar coincidencias (las mide `tests/test_mem_lexicon_multiconsulta.py` con casos de abstención):
  · se compara la PALABRA ENTERA ya plegada (sin tildes, minúsculas), NO la raíz: «ordenar» no es «ordenador» y «cotxera» no es
    «cotxe»; los plurales van listados a mano;
  · solo sustantivos de dominio poco ambiguos. Fuera a propósito: «sou» (en catalán «sois» y «sueldo»), «home» (en catalán
    «hombre»), «papa»/«mama», «paga», «cumple», «flat», «sobremesa», «notebook», «estudio», «carro», «auto», verbos.
  · la etiqueta solo existe en la búsqueda: no cambia `content_terms`, ni la deduplicación (`decide_op`), ni el olvido.
"""
from __future__ import annotations

import re
from functools import lru_cache

from app.core.bm25 import fold

# Cada tupla es un concepto. Formas en minúscula; se pliegan (tildes fuera) al construir el mapa.
GRUPOS: tuple[tuple[str, ...], ...] = (
    ("ordenador", "ordenadores", "ordinador", "ordinadors", "computadora", "computadoras", "computador", "computadores",
     "computer", "computers", "portátil", "portátiles", "portàtil", "portàtils", "laptop", "laptops", "pc", "macbook"),
    ("móvil", "móviles", "mòbil", "mòbils", "celular", "smartphone", "teléfono", "telèfon", "phone", "iphone"),
    ("trabajo", "trabajos", "feina", "treball", "job", "empleo", "curro"),
    ("empresa", "empresas", "compañía", "companyia", "company"),
    ("sueldo", "salario", "salari", "salary", "nómina", "nòmina"),
    ("coche", "coches", "cotxe", "cotxes", "car", "automóvil"),
    ("moto", "motos", "motocicleta", "motorbike", "motorcycle"),
    ("bici", "bicis", "bicicleta", "bicicletas", "bicicletes", "bike", "bicycle"),
    ("piso", "pis", "apartamento", "apartament", "apartment", "vivienda", "habitatge"),
    ("perro", "perros", "gos", "gossos", "dog", "dogs", "perrita", "perrito"),
    ("gato", "gatos", "gat", "gats", "cat", "cats", "gatita", "gatito"),
    ("hermana", "germana", "sister"),
    ("hermano", "germà", "brother"),
    ("madre", "mare", "mother", "mom", "mum"),
    ("padre", "pare", "father", "dad"),
    ("novia", "novio", "xicota", "xicot", "pareja", "parella", "girlfriend", "boyfriend", "partner"),
    ("médico", "metge", "metgessa", "doctor", "doctora"),
    ("dentista", "dentist", "odontólogo"),
    ("universidad", "universitat", "university", "uni", "facultad", "facultat"),
    ("instituto", "institut", "insti"),
    ("prácticas", "pràctiques", "internship", "becario", "becari"),
    ("idioma", "idiomas", "idiomes", "llengua", "llengües", "language", "languages"),
    ("café", "cafè", "coffee", "cortado", "tallat"),
    ("cumpleaños", "aniversari", "birthday"),
    ("vacaciones", "vacances", "holidays", "vacation"),
    ("alergia", "alergias", "al·lèrgia", "allergy", "alérgico", "al·lèrgic", "allergic"),
    ("gimnasio", "gimnàs", "gym"),
    ("sistema operativo", "linux", "ubuntu", "windows", "macos", "debian", "fedora"),
)

_W = re.compile(r"\w+")


def _toks(texto: str) -> list[str]:
    return _W.findall(fold(texto).replace("l·l", "ll"))


@lru_cache(maxsize=1)
def _mapa() -> dict[str, str]:
    m: dict[str, str] = {}
    for n, grupo in enumerate(GRUPOS):
        tag = f"qx{n:02d}"
        for forma in grupo:
            if " " in forma:                       # las frases (p. ej. «sistema operativo») no se expanden: solo nombran el grupo
                continue
            for t in _toks(forma):
                m.setdefault(t, tag)
    return m


@lru_cache(maxsize=20000)
def tags_of(texto: str) -> frozenset[str]:
    """Etiquetas de concepto de un texto (vacío si no nombra ninguno). Sin estado: misma entrada, misma salida."""
    m = _mapa()
    return frozenset(m[t] for t in _toks(texto or "") if t in m)


def tagged(texto: str) -> str:
    """El texto con sus etiquetas al final (para BM25). Si no nombra ningún concepto, devuelve el mismo texto."""
    t = tags_of(texto)
    return f"{texto} {' '.join(sorted(t))}" if t else texto


def tags_consulta(texto: str) -> frozenset[str]:
    """Etiquetas de la CONSULTA; `ANDROMEDA_MEM_LEXICON=0` las apaga (A/B en el Mac: `eval/memory/run.py --sin-lexico`)."""
    import os
    if os.environ.get("ANDROMEDA_MEM_LEXICON", "1").strip().lower() in ("0", "false", "no", "off"):
        return frozenset()
    return tags_of(texto)
