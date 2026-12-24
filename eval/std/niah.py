"""eval/std/niah.py — «aguja en el pajar» al estilo RULER (Hsieh et al., 2024), GENERADO en local (sin descarga).

Réplica de las tareas `niah_single_1` (pajar de ruido: «The grass is green. The sky is blue…») y `niah_multikey_1` (además de
la aguja, otras agujas con claves distintas como distractores) con la plantilla de RULER. Puntuación como RULER: acierto si el
valor exacto aparece en la respuesta. NO es la suite RULER completa (13 tareas, pajar de ensayos): es su núcleo NIAH, a varias
longitudes hasta el contexto configurado (`num_ctx`) y a varias profundidades.

Longitudes en tokens ESTIMADOS (≈ 4 caracteres/token en inglés). El informe dice la longitud nominal; la real depende del tokenizador.
"""
from __future__ import annotations

import random

RUIDO = "The grass is green. The sky is blue. The sun is yellow. Here we go. There and back again. "
LONGITUDES = (1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072)
PROFUNDIDADES = (0.0, 0.25, 0.5, 0.75, 1.0)
PLANTILLA = ("Some special magic numbers are hidden within the following text. Make sure to memorize it. I will quiz you about "
             "the numbers afterwards.\n{contexto}\nWhat is the special magic number for {clave} mentioned in the provided text?")
PREFIJO = "The special magic number for {clave} mentioned in the provided text is"
_PALABRAS = ("amber", "basalt", "cobalt", "delta", "ember", "fjord", "garnet", "harbor", "indigo", "juniper", "kestrel", "lagoon",
             "meadow", "nectar", "onyx", "prairie", "quartz", "raven", "saffron", "tundra", "umber", "violet", "willow", "zephyr")


def longitudes_hasta(num_ctx: int, margen: int = 512) -> list[int]:
    return [n for n in LONGITUDES if n + margen <= num_ctx]


def generar(num_ctx: int, *, semilla: int = 20261125, distractores: int = 0) -> list[dict]:
    """Un ítem por (longitud, profundidad). Determinista: misma semilla ⇒ mismos números."""
    rng = random.Random(semilla + distractores)
    items = []
    for L in longitudes_hasta(num_ctx):
        for d in PROFUNDIDADES:
            clave = "-".join(rng.sample(_PALABRAS, 2))
            valor = str(rng.randrange(1_000_000, 9_999_999))
            agujas = [f"One of the special magic numbers for {clave} is: {valor}. "]
            for _ in range(distractores):
                k2 = "-".join(rng.sample(_PALABRAS, 2))
                while k2 == clave:
                    k2 = "-".join(rng.sample(_PALABRAS, 2))
                agujas.append(f"One of the special magic numbers for {k2} is: {rng.randrange(1_000_000, 9_999_999)}. ")
            frases = [RUIDO] * max(1, (L * 4 - len(PLANTILLA) - sum(map(len, agujas))) // len(RUIDO))
            pos = round(d * len(frases))
            frases.insert(pos, agujas[0])
            for a in agujas[1:]:
                frases.insert(rng.randrange(len(frases) + 1), a)
            items.append({"id": f"niah-{'mk' if distractores else 's'}-{L}-{int(d * 100)}", "longitud": L, "profundidad": d,
                          "clave": clave, "valor": valor, "contexto": "".join(frases)})
    return items


def mensajes(item: dict) -> list[dict]:
    return [{"role": "user", "content": PLANTILLA.format(contexto=item["contexto"], clave=item["clave"]) + "\n"
             + PREFIJO.format(clave=item["clave"])}]


def acierto(item: dict, respuesta: str) -> bool:
    return item["valor"] in (respuesta or "")
