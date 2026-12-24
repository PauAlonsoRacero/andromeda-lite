"""Genera cases.jsonl: «mini-LongMemEval-es» (§4.17-6). 5 habilidades × 10 casos, castellano y catalán.

Cada caso: un historial sintético de recuerdos (id, texto, días de antigüedad respecto a `as_of`),
una consulta y lo esperado. Se escribe a mano a propósito: son datos de prueba, no de entrenamiento.

Habilidades: extraccion · multisesion · temporal · actualizacion · abstencion
"""
import json
from pathlib import Path

AS_OF = "2026-10-19"
C = []


def caso(skill, lang, query, mems, expect, **extra):
    C.append({"id": f"{skill[:3]}-{sum(1 for c in C if c['skill'] == skill) + 1:02d}", "skill": skill, "lang": lang,
              "as_of": AS_OF, "query": query,
              "memories": [{"id": i, "text": t, "days_ago": d} for i, t, d in mems], "expect": expect, **extra})


# ── 1. Extracción de información ────────────────────────────────────────────
E1 = [
 ("es", "¿En qué empresa hago las prácticas?", [("a", "Hago las prácticas en Aritex, en el departamento de automatización", 40), ("b", "Me gusta jugar al ajedrez los domingos", 90), ("c", "Mi portátil tiene 16 GB de RAM", 30)], ["a"]),
 ("es", "¿Qué coche me gusta?", [("a", "Me gusta el Audi TT de segunda mano", 60), ("b", "Vivo en Badalona, cerca del puerto", 80), ("c", "Mi color favorito es el azul marino", 20)], ["a"]),
 ("ca", "On visc?", [("a", "Visc a Badalona, al barri de Llefià", 100), ("b", "M'agrada molt el cafè amb llet", 50), ("c", "Estic estudiant ASIR a l'institut", 70)], ["a"]),
 ("ca", "Quin màster vull fer?", [("a", "Vull fer el màster d'IA i Big Data a Monlau", 45), ("b", "Tinc un gat que es diu Pixel", 120), ("c", "Treballo amb Python i FastAPI", 30)], ["a"]),
 ("es", "¿Cómo se llama mi gato?", [("a", "Mi gato se llama Pixel y tiene tres años", 200), ("b", "Mi hermana estudia Medicina en Barcelona", 150), ("c", "Prefiero respuestas cortas y directas", 10)], ["a"]),
 ("es", "¿Qué lenguaje de programación uso más?", [("a", "Programo sobre todo en Python y a veces en TypeScript", 35), ("b", "Quiero aprender Rust el año que viene", 60), ("c", "Mi horario de prácticas es de 8 a 15", 25)], ["a"]),
 ("ca", "Quin és el meu objectiu financer?", [("a", "El meu objectiu és tenir 500.000 CHF invertits el 2033", 55), ("b", "Faig servir un portàtil amb Linux", 40), ("c", "Em llevo a les set cada dia", 20)], ["a"]),
 ("es", "¿Cuál es mi GPU?", [("a", "Mi GPU es una RTX 4060 de 8 GB", 70), ("b", "Mi cumpleaños es en marzo", 300), ("c", "Estudio por las tardes en el instituto", 15)], ["a"]),
 ("ca", "Com es diu la meva germana?", [("a", "La meva germana es diu Laia i viu a Girona", 160), ("b", "M'agrada el futbol sala", 80), ("c", "Tinc examen d'Xarxes la setmana vinent", 5)], ["a"]),
 ("es", "¿Qué música escucho para concentrarme?", [("a", "Para concentrarme escucho lofi y música instrumental", 25), ("b", "Soy de Badalona", 400), ("c", "El proyecto Andromeda funciona en local con Ollama", 12)], ["a"]),
]
for lang, q, m, e in E1:
    caso("extraccion", lang, q, m, e)

# ── 2. Razonamiento entre sesiones (hacen falta dos recuerdos) ──────────────
E2 = [
 ("es", "¿Qué estudio y dónde hago las prácticas?", [("a", "Estudio ASIR en el instituto", 70), ("b", "Hago las prácticas en Aritex", 40), ("c", "Me gusta el ajedrez", 90)], ["a", "b"]),
 ("ca", "Quin sou i on visc?", [("a", "Em dic Pau i tinc vint anys", 200), ("b", "Visc a Badalona", 150), ("c", "El meu gat es diu Pixel", 180)], ["a", "b"]),
 ("es", "¿Qué lenguajes uso y para qué proyecto?", [("a", "Uso Python y TypeScript", 30), ("b", "Estoy construyendo Andromeda, una IA local", 20), ("c", "Mi hermana vive en Girona", 120)], ["a", "b"]),
 ("es", "¿Cuánto invierto al mes y cuál es mi meta?", [("a", "Invierto 500 euros al mes", 25), ("b", "Mi meta es llegar a 500.000 CHF en 2033", 55), ("c", "El café me gusta con leche", 60)], ["a", "b"]),
 ("ca", "Quin ordinador tinc i quin sistema faig servir?", [("a", "Tinc un portàtil amb 16 GB de RAM", 80), ("b", "Faig servir Linux amb Ubuntu", 75), ("c", "M'agrada el cafè", 10)], ["a", "b"]),
 ("es", "¿A qué hora salgo de las prácticas y qué hago después?", [("a", "Salgo de las prácticas a las 15:00", 20), ("b", "Por las tardes estudio en el instituto", 22), ("c", "Mi color favorito es el azul", 100)], ["a", "b"]),
 ("es", "¿Cómo se llaman mi gato y mi hermana?", [("a", "Mi gato se llama Pixel", 200), ("b", "Mi hermana se llama Laia", 160), ("c", "Quiero aprender Rust", 60)], ["a", "b"]),
 ("ca", "Quina GPU tinc i amb quin model local la provo?", [("a", "La meva GPU és una RTX 4060", 70), ("b", "Provo models locals amb Ollama, sobretot qwen3", 30), ("c", "Em llevo a les set", 20)], ["a", "b"]),
 ("es", "¿Qué certificación quiero y qué estudio ahora?", [("a", "Quiero sacarme la certificación de AWS", 50), ("b", "Ahora estudio ASIR", 70), ("c", "Me gusta correr los sábados", 45)], ["a", "b"]),
 ("ca", "On treballo i com hi vaig?", [("a", "Treballo a Aritex fent pràctiques", 40), ("b", "Vaig a la feina amb tren de rodalies", 38), ("c", "Tinc un gat", 100)], ["a", "b"]),
]
for lang, q, m, e in E2:
    caso("multisesion", lang, q, m, e, need_all=True)

# ── 3. Razonamiento temporal (la consulta lleva tiempo relativo) ────────────
E3 = [
 ("es", "¿Qué comentamos la semana pasada?", [("a", "Quedamos en revisar el backlog de Andromeda", 6), ("b", "Hablamos de la inversión mensual en fondos", 40), ("c", "Hablamos de las prácticas", 90)], ["a"]),
 ("es", "¿Qué me dijiste el mes pasado sobre el máster?", [("a", "El máster de Monlau empieza en septiembre", 35), ("b", "El máster tiene módulo de AWS", 3), ("c", "Hablamos de ajedrez", 100)], ["a"]),
 ("ca", "Què vam parlar la setmana passada?", [("a", "Vam parlar de com muntar el pipeline de CI", 5), ("b", "Vam parlar del màster", 50), ("c", "Vam parlar del gat", 120)], ["a"]),
 ("es", "¿Qué decidí ayer?", [("a", "Decidí usar SQLite con FTS5 para los chats", 1), ("b", "Decidí cambiar de portátil", 70), ("c", "Decidí aprender Rust", 30)], ["a"]),
 ("es", "¿Qué compré en septiembre?", [("a", "En septiembre compré un monitor de 27 pulgadas", 40), ("b", "En agosto compré un teclado mecánico", 70), ("c", "Ayer compré café", 1)], ["a"]),
 ("ca", "Què vaig decidir el mes passat?", [("a", "Vaig decidir apujar la inversió a 600 euros", 33), ("b", "Vaig decidir canviar el portàtil", 150), ("c", "Ahir vaig decidir anar a córrer", 1)], ["a"]),
 ("es", "¿De qué hablamos hace dos semanas?", [("a", "Hablamos de los permisos del agente", 14), ("b", "Hablamos del instalador de Windows", 4), ("c", "Hablamos de las prácticas", 60)], ["a"]),
 ("es", "¿Qué tarea tenía esta semana?", [("a", "Esta semana tengo que entregar el informe de redes", 2), ("b", "El mes que viene empiezo el módulo de AWS", 20), ("c", "El año pasado hice el curso de Linux", 330)], ["a"]),
 ("ca", "Què vaig fer el cap de setmana passat?", [("a", "El cap de setmana vaig acabar la fase de documents", 2), ("b", "Fa dos mesos vaig provar Ollama", 60), ("c", "Fa un any vaig començar ASIR", 400)], ["a"]),
 ("es", "¿Qué me recomendaste hace unos días?", [("a", "Me recomendaste fijar num_ctx por sesión", 4), ("b", "Me recomendaste el ETF VWCE", 90), ("c", "Me recomendaste leer sobre Docker", 200)], ["a"]),
]
for lang, q, m, e in E3:
    caso("temporal", lang, q, m, e)

# ── 4. Actualización de conocimiento (el dato nuevo sustituye al viejo) ─────
E4 = [
 ("es", "¿Dónde vivo?", [("old", "Vivo en Badalona", 300), ("new", "Ahora vivo en Barcelona, me mudé hace un mes", 30), ("x", "Me gusta el ajedrez", 80)], ["new"]),
 ("es", "¿Cuánto invierto al mes?", [("old", "Invierto 300 euros al mes", 200), ("new", "Ahora invierto 500 euros al mes", 25), ("x", "Mi gato se llama Pixel", 90)], ["new"]),
 ("ca", "Amb quin llenguatge programo?", [("old", "Programo sobretot en Java", 400), ("new", "Ara programo sobretot en Python", 40), ("x", "Visc a Badalona", 70)], ["new"]),
 ("es", "¿Qué modelo local uso?", [("old", "Uso llama3 como modelo local", 150), ("new", "Ya no uso llama3, ahora uso qwen3", 20), ("x", "Estudio ASIR", 60)], ["new"]),
 ("es", "¿Cuál es mi horario de prácticas?", [("old", "Mi horario de prácticas es de 9 a 14", 120), ("new", "Mi horario de prácticas cambió a de 8 a 15", 15), ("x", "Me gusta el cine", 90)], ["new"]),
 ("ca", "Quin màster vull fer?", [("old", "Vull fer un màster de ciberseguretat", 250), ("new", "He canviat d'idea: vull fer el màster d'IA i Big Data", 35), ("x", "Tinc un gat", 100)], ["new"]),
 ("es", "¿En qué empresa trabajo?", [("old", "Trabajo en una tienda de informática", 500), ("new", "Ahora trabajo en Aritex haciendo prácticas", 40), ("x", "Mi hermana estudia Medicina", 130)], ["new"]),
 ("es", "¿Qué sistema operativo uso?", [("old", "Uso Windows 10 en mi portátil", 350), ("new", "Cambié a Linux Ubuntu en mi portátil", 60), ("x", "Me gusta el café", 20)], ["new"]),
 ("ca", "Quin és el meu objectiu d'estalvi?", [("old", "El meu objectiu és arribar a 20.000 euros aquest any", 110), ("new", "He corregit l'objectiu: arribar a 20.000 euros abans de setembre", 30), ("x", "Em llevo a les set", 25)], ["new"]),
 ("es", "¿Cómo se llama mi proyecto?", [("old", "Mi proyecto se llama Orquesta", 180), ("new", "Mi proyecto ahora se llama Andromeda", 45), ("x", "Corro los sábados", 50)], ["new"]),
]
for lang, q, m, e in E4:
    caso("actualizacion", lang, q, m, e, stale=["old"])

# ── 5. Abstención (nada de lo guardado responde: no debe devolverse nada) ───
BASE = [("a", "Me gusta el color negro", 90), ("b", "Vivo en Badalona", 100), ("c", "Mi gato se llama Pixel", 120), ("d", "Hago prácticas en Aritex", 40)]
E5 = [
 ("es", "¿Qué puedes hacer?"), ("es", "¿Cuál es la capital de Australia?"), ("ca", "Quin temps farà demà?"),
 ("es", "¿Cuántos hermanos tengo?"), ("es", "¿Qué tipo de sangre tengo?"), ("ca", "Quin és el meu número de la sort?"),
 ("es", "¿Cuál es mi equipo de fútbol?"), ("es", "Escribe un poema sobre el mar"), ("ca", "Com es fa una truita de patates?"),
 ("es", "¿Qué hora es en Tokio?"),
]
for lang, q in E5:
    caso("abstencion", lang, q, BASE, [], abstain=True)

Path(__file__).with_name("cases.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in C) + "\n", encoding="utf-8")
print(len(C), "casos")
