"""samples.py — muestras de los entornos: con qué empezar cuando todavía no hay nada. Son datos nuestros (nunca código) que pasan por los
mismos constructores que las peticiones (`artifacts/gen`), así que se maquetan y se validan igual que lo que crea el modelo.

Los textos van como (español, inglés): español para es/ca y, para lo demás, inglés. Los nombres de las tarjetas están en la interfaz (6 idiomas)."""
from __future__ import annotations

import json
from functools import lru_cache

from app.artifacts.gen import board, design, grid, page, text
from app.artifacts.gen.base import Job

SPANISH = ("es", "ca")


def _t(v, i: int):
    """Resuelve los pares (es, en) dentro de listas y objetos."""
    if isinstance(v, tuple):
        return v[i]
    if isinstance(v, list):
        return [_t(x, i) for x in v]
    return {k: _t(x, i) for k, x in v.items()} if isinstance(v, dict) else v


def _b(titulo, *puntos):
    return {"layout": "bullets", "title": titulo, "bullets": list(puntos)}


def _nota(i, texto, grupo=0, tipo="nota"):
    return {"id": i, "text": texto, "group": grupo, "type": tipo}


DOCS = {
    "informe": ("""# Informe trimestral

**Resumen.** Escribe aquí, en dos o tres frases, qué ha pasado y qué recomiendas.

## Resultados

| Indicador | Objetivo | Resultado | Variación |
|---|---|---|---|
| Ingresos | 120.000 € | 131.500 € | +9,6 % |
| Clientes nuevos | 40 | 46 | +15 % |
| Tiempo de respuesta | 24 h | 19 h | −21 % |

## Qué ha funcionado

- El nuevo proceso de alta reduce un día la espera.
- Las renovaciones llegan antes gracias al aviso automático.

## Riesgos

- Dos proveedores concentran el 60 % del gasto.

## Siguientes pasos

1. Negociar un segundo proveedor.
2. Revisar el objetivo de clientes para el próximo trimestre.
""", """# Quarterly report

**Summary.** Say in two or three sentences what happened and what you recommend.

## Results

| Metric | Target | Actual | Change |
|---|---|---|---|
| Revenue | €120,000 | €131,500 | +9.6% |
| New customers | 40 | 46 | +15% |
| Response time | 24 h | 19 h | −21% |

## What worked

- The new onboarding process saves a day of waiting.
- Renewals come in earlier thanks to the automatic reminder.

## Risks

- Two suppliers account for 60% of spending.

## Next steps

1. Negotiate a second supplier.
2. Review the customer target for next quarter.
"""),
    "acta": ("""# Acta de reunión

**Fecha:** 12 de mayo · **Duración:** 45 min · **Asistentes:** Ana, Marc, Lucía

## Temas tratados

- Estado del lanzamiento y fechas pendientes.
- Reparto del soporte durante el verano.

## Decisiones

- El lanzamiento se mantiene para el 3 de junio.
- El soporte se turna cada dos semanas.

## Tareas

| Tarea | Responsable | Fecha |
|---|---|---|
| Cerrar la lista de cambios | Marc | 19 de mayo |
| Preparar el calendario de turnos | Lucía | 21 de mayo |
| Avisar a los clientes piloto | Ana | 26 de mayo |
""", """# Meeting notes

**Date:** 12 May · **Length:** 45 min · **Attendees:** Ana, Marc, Lucía

## Topics

- Launch status and pending dates.
- Support rota over the summer.

## Decisions

- The launch stays on 3 June.
- Support rotates every two weeks.

## Action items

| Task | Owner | Due |
|---|---|---|
| Close the change list | Marc | 19 May |
| Prepare the rota | Lucía | 21 May |
| Tell the pilot customers | Ana | 26 May |
"""),
    "propuesta": ("""# Propuesta de proyecto

## Contexto

Describe la situación actual y el problema que quieres resolver.

## Qué proponemos

- Una primera versión en seis semanas con lo imprescindible.
- Una prueba con diez personas antes de abrirla a todo el mundo.

## Calendario y coste

| Fase | Duración | Coste |
|---|---|---|
| Diseño | 2 semanas | 3.000 € |
| Desarrollo | 3 semanas | 6.500 € |
| Prueba y ajustes | 1 semana | 1.500 € |

## Qué necesitamos

> Una persona de contacto con capacidad de decisión y acceso a los datos de ejemplo.

## Siguiente paso

Reunión de arranque para cerrar el alcance.
""", """# Project proposal

## Context

Describe the current situation and the problem you want to solve.

## What we propose

- A first version in six weeks with the essentials.
- A trial with ten people before opening it to everyone.

## Schedule and cost

| Phase | Length | Cost |
|---|---|---|
| Design | 2 weeks | €3,000 |
| Development | 3 weeks | €6,500 |
| Trial and fixes | 1 week | €1,500 |

## What we need

> One contact who can make decisions, and access to sample data.

## Next step

A kick-off meeting to agree the scope.
"""),
    "guia": ("""# Guía paso a paso

Explica en una frase qué se consigue al terminar y cuánto se tarda.

## Antes de empezar

- Qué hace falta tener instalado.
- Qué permisos se necesitan.

## 1. Preparar

Describe la primera acción y cómo saber que ha salido bien.

## 2. Configurar

```
nombre = "mi-proyecto"
modo = "local"
```

## 3. Comprobar

Indica qué debe verse en pantalla.

## Si algo falla

| Síntoma | Causa probable | Solución |
|---|---|---|
| No arranca | Falta un permiso | Revisa el paso anterior |
| Va lento | Hay otra tarea abierta | Ciérrala y repite |
""", """# Step-by-step guide

Say in one sentence what you get at the end and how long it takes.

## Before you start

- What needs to be installed.
- Which permissions are needed.

## 1. Prepare

Describe the first action and how to tell it worked.

## 2. Configure

```
name = "my-project"
mode = "local"
```

## 3. Check

Say what should appear on screen.

## If something fails

| Symptom | Likely cause | Fix |
|---|---|---|
| It does not start | A permission is missing | Go back to the previous step |
| It is slow | Another task is open | Close it and try again |
"""),
}

SLIDES = {
    "blanco": {"title": ("Presentación", "Presentation"), "theme": "claro", "slides": [
        {"layout": "title", "title": ("Título de la presentación", "Presentation title"), "subtitle": ("Una línea que la resume", "One line that sums it up")}]},
    "propuesta": {"title": ("Propuesta", "Proposal"), "theme": "sobrio", "slides": [
        {"layout": "title", "title": ("Una propuesta para ahorrar tiempo", "A proposal to save time"), "subtitle": ("Nombre · fecha", "Name · date")},
        _b(("El problema", "The problem"), ("Cada pedido se copia a mano en tres sitios", "Every order is copied by hand into three places"),
           ("Los errores se descubren cuando ya es tarde", "Mistakes are found when it is too late"), ("El equipo pierde seis horas por semana", "The team loses six hours a week")),
        {"layout": "two_columns", "title": ("Antes y después", "Before and after"), "left": [("Copiar y pegar", "Copy and paste"), ("Sin historial", "No history")],
         "right": [("Un solo registro", "A single record"), ("Todo queda anotado", "Everything is logged")]},
        {"layout": "table", "title": ("Fases y coste", "Phases and cost"), "table": {"header": [("Fase", "Phase"), ("Plazo", "Time"), ("Coste", "Cost")], "rows": [
            [("Diseño", "Design"), ("2 semanas", "2 weeks"), "3.000 €"], [("Desarrollo", "Development"), ("3 semanas", "3 weeks"), "6.500 €"], [("Prueba", "Trial"), ("1 semana", "1 week"), "1.500 €"]]}},
        _b(("Siguientes pasos", "Next steps"), ("Aprobar el alcance", "Approve the scope"), ("Elegir al equipo piloto", "Choose the pilot team"), ("Empezar el lunes", "Start on Monday"))]},
    "resultados": {"title": ("Resultados", "Results"), "theme": "oscuro", "slides": [
        {"layout": "title", "title": ("Resultados del trimestre", "Quarterly results"), "subtitle": ("Qué ha pasado y qué viene ahora", "What happened and what comes next")},
        {"layout": "chart", "title": ("Las ventas crecen cada mes", "Sales grow every month"), "chart": {"kind": "bar", "categories": [("Enero", "January"), ("Febrero", "February"), ("Marzo", "March")],
         "series": [{"name": ("Ventas", "Sales"), "values": [32, 41, 53]}]}},
        _b(("Qué lo explica", "What explains it"), ("Más repetición de compra", "More repeat purchases"), ("Entrega un día más rápida", "Delivery is a day faster"), ("Mejor precio en el plan anual", "A better price on the annual plan")),
        {"layout": "quote", "quote": ("Lo que no se mide no se puede mejorar.", "What is not measured cannot be improved."), "title": ""},
        _b(("Próximo trimestre", "Next quarter"), ("Abrir el segundo canal", "Open the second channel"), ("Reducir devoluciones a la mitad", "Halve the returns"))]},
    "clase": {"title": ("Clase", "Lesson"), "theme": "claro", "slides": [
        {"layout": "title", "title": ("Cómo funciona una red local", "How a local network works"), "subtitle": ("Clase 1", "Lesson 1")},
        _b(("Qué vas a aprender", "What you will learn"), ("Qué es una dirección IP", "What an IP address is"), ("Qué hace un router", "What a router does"), ("Cómo comprobar la conexión", "How to check the connection")),
        {"layout": "two_columns", "title": ("Switch y router", "Switch and router"), "left": [("Une equipos de la misma red", "Joins devices on one network"), ("Usa direcciones MAC", "Uses MAC addresses")],
         "right": [("Une redes distintas", "Joins different networks"), ("Usa direcciones IP", "Uses IP addresses")]},
        _b(("Ejercicio", "Exercise"), ("Anota la IP de tu equipo", "Write down your device's IP"), ("Haz ping a un compañero", "Ping a classmate"), ("Explica el resultado", "Explain the result"))]},
}

SHEET = {
    "presupuesto": {"title": ("Presupuesto mensual", "Monthly budget"), "header": [("Concepto", "Item"), ("Previsto", "Planned"), "Real", ("Diferencia", "Difference")], "rows": [
        [("Ingresos", "Income"), 1800, 1850, "=C2-B2"], [("Alquiler", "Rent"), -650, -650, "=C3-B3"], [("Comida", "Food"), -260, -284, "=C4-B4"], [("Transporte", "Transport"), -50, -46, "=C5-B5"],
        [("Ocio", "Leisure"), -120, -95, "=C6-B6"], [("Ahorro", "Savings"), -300, -300, "=C7-B7"], [("Queda", "Left over"), "=SUM(B2:B7)", "=SUM(C2:C7)", "=C8-B8"]]},
    "tareas": {"title": ("Seguimiento de tareas", "Task tracker"), "header": [("Tarea", "Task"), ("Responsable", "Owner"), ("Estado", "Status"), ("Horas", "Hours"), ("Hechas", "Done"), ("Avance", "Progress")], "rows": [
        [("Definir el alcance", "Define the scope"), "Ana", ("Hecha", "Done"), 6, 6, "=ROUND(E2/D2,2)"], [("Diseñar las pantallas", "Design the screens"), "Marc", ("En curso", "In progress"), 20, 12, "=ROUND(E3/D3,2)"],
        [("Preparar los datos", "Prepare the data"), "Lucía", ("En curso", "In progress"), 10, 4, "=ROUND(E4/D4,2)"], [("Probar con clientes", "Test with customers"), "Ana", ("Pendiente", "To do"), 12, 0, "=ROUND(E5/D5,2)"],
        ["Total", "", "", "=SUM(D2:D5)", "=SUM(E2:E5)", "=ROUND(E6/D6,2)"]]},
    "ventas": {"title": ("Ventas por producto", "Sales by product"), "header": [("Producto", "Product"), ("Unidades", "Units"), ("Precio", "Price"), ("Ingresos", "Revenue"), ("Peso", "Share")], "rows": [
        [("Café en grano", "Coffee beans"), 140, 12.5, "=B2*C2", "=ROUND(D2/D6,2)"], [("Té verde", "Green tea"), 85, 9, "=B3*C3", "=ROUND(D3/D6,2)"], [("Taza", "Mug"), 60, 14, "=B4*C4", "=ROUND(D4/D6,2)"],
        [("Molinillo", "Grinder"), 12, 48, "=B5*C5", "=ROUND(D5/D6,2)"], ["Total", "=SUM(B2:B5)", "", "=SUM(D2:D5)", "=SUM(E2:E5)"]]},
    "notas": {"title": ("Calificaciones", "Grades"), "header": [("Alumno", "Student"), ("Examen", "Exam"), ("Prácticas", "Labs"), ("Proyecto", "Project"), "Final", ("Resultado", "Result")], "rows": [
        *[[n, a, b, c, f"=ROUND(B{i}*0.4+C{i}*0.3+D{i}*0.3,1)", (f'=IF(E{i}>=5,"Apto","No apto")', f'=IF(E{i}>=5,"Pass","Fail")')]
          for i, (n, a, b, c) in enumerate((("Aina", 7.5, 8, 9), ("Bruno", 4, 6, 5), ("Clara", 9, 8.5, 9.5), ("Dani", 3.5, 5, 4)), 2)],
        [("Media", "Average"), "=ROUND(AVERAGE(B2:B5),1)", "=ROUND(AVERAGE(C2:C5),1)", "=ROUND(AVERAGE(D2:D5),1)", "=ROUND(AVERAGE(E2:E5),1)", ""]]},
}

_MESES = [("ene", "Jan"), ("feb", "Feb"), ("mar", "Mar"), ("abr", "Apr"), ("may", "May"), ("jun", "Jun")]


def _tabla(claves: list, base: list[list[float]]) -> list:
    return [[i + 1, m, k, *(v[i] for v in serie)] for i, m in enumerate(_MESES) for k, serie in zip(claves, base, strict=True)]


# Cada panel lleva su tabla: `cols` y `rows` acaban en un CSV del espacio de trabajo, que se puede abrir y cambiar.
DATA = {
    "ventas": {"name": ("ejemplo-ventas", "sample-sales"), "columns": ["orden", ("mes", "month"), ("region", "region"), ("ventas", "sales")], "title": ("Panel de ventas", "Sales dashboard"),
               "rows": _tabla([("Norte", "North"), ("Centro", "Centre"), ("Sur", "South")], [[[31, 34, 38, 41, 45, 52]], [[24, 23, 27, 30, 29, 33]], [[15, 18, 17, 21, 26, 28]]]), "widgets": [
                   ["stat", ("Ventas totales", "Total sales"), "SELECT SUM({3}) AS total FROM data"], ["stat", ("Mejor mes", "Best month"), "SELECT MAX(v) AS total FROM (SELECT SUM({3}) AS v FROM data GROUP BY {0}) AS x"],
                   ["line", ("Evolución", "Trend"), "SELECT {1}, SUM({3}) AS total FROM data GROUP BY {0}, {1} ORDER BY {0}"], ["bar", ("Por región", "By region"), "SELECT {2}, SUM({3}) AS total FROM data GROUP BY {2} ORDER BY total DESC"]]},
    "gastos": {"name": ("ejemplo-gastos", "sample-expenses"), "columns": ["orden", ("mes", "month"), ("categoria", "category"), ("importe", "amount")], "title": ("Gastos del hogar", "Household expenses"),
               "rows": _tabla([("Vivienda", "Housing"), ("Comida", "Food"), ("Transporte", "Transport"), ("Ocio", "Leisure")],
                              [[[650] * 6], [[284, 262, 301, 275, 290, 268]], [[46, 52, 48, 50, 61, 44]], [[95, 60, 130, 88, 142, 170]]]), "widgets": [
                   ["stat", ("Gasto total", "Total spending"), "SELECT SUM({3}) AS total FROM data"], ["stat", ("Media al mes", "Monthly average"), "SELECT ROUND(SUM({3}) / 6.0, 0) AS media FROM data"],
                   ["pie", ("En qué se va", "Where it goes"), "SELECT {2}, SUM({3}) AS total FROM data GROUP BY {2} ORDER BY total DESC"], ["bar", ("Mes a mes", "Month by month"), "SELECT {1}, SUM({3}) AS total FROM data GROUP BY {0}, {1} ORDER BY {0}"]]},
    "web": {"name": ("ejemplo-web", "sample-website"), "columns": ["orden", ("mes", "month"), ("canal", "channel"), ("visitas", "visits"), ("altas", "signups")], "title": ("Visitas y altas", "Visits and sign-ups"),
            "rows": _tabla([("Buscador", "Search"), ("Redes", "Social"), ("Directo", "Direct")], [[[820, 910, 990, 1120, 1240, 1390], [41, 44, 52, 61, 70, 81]], [[430, 520, 480, 610, 700, 660], [12, 16, 13, 19, 24, 21]],
                                                                                                  [[300, 310, 325, 340, 335, 360], [21, 22, 25, 26, 24, 29]]]), "widgets": [
                ["stat", ("Visitas", "Visits"), "SELECT SUM({3}) AS total FROM data"], ["stat", ("Altas", "Sign-ups"), "SELECT SUM({4}) AS total FROM data"],
                ["line", ("Visitas y altas por mes", "Visits and sign-ups by month"), "SELECT {1}, SUM({3}) AS {3}, SUM({4}) AS {4} FROM data GROUP BY {0}, {1} ORDER BY {0}"],
                ["bar", ("Altas por cada 100 visitas", "Sign-ups per 100 visits"), "SELECT {2}, ROUND(SUM({4}) * 100.0 / SUM({3}), 1) AS tasa FROM data GROUP BY {2} ORDER BY tasa DESC"]]},
    "encuesta": {"name": ("ejemplo-encuesta", "sample-survey"), "columns": ["orden", ("tema", "topic"), ("respuesta", "answer"), ("votos", "votes")], "title": ("Resultados de una encuesta", "Survey results"),
                 "rows": [[i, a, b, n] for i, (a, b, n) in enumerate([(t, r, n) for t, ns in ((("Facilidad", "Ease of use"), (64, 25, 11)), (("Precio", "Price"), (38, 34, 28)), (("Soporte", "Support"), (71, 20, 9)))
                                                                      for r, n in zip((("Bien", "Good"), ("Regular", "Fair"), ("Mal", "Poor")), ns, strict=True)], 1)], "widgets": [
                     ["stat", ("Respuestas", "Answers"), "SELECT SUM({3}) AS total FROM data"], ["bar", ("Valoración general", "Overall rating"), "SELECT {2}, SUM({3}) AS total FROM data GROUP BY {2} ORDER BY total DESC"],
                     ["table", ("Detalle por tema", "Detail by topic"), "SELECT {1}, {2}, {3} FROM data ORDER BY {0}"]]},
}

DESIGN = {
    "publicacion": {"format": "cuadrado", "palette": "pizarra", "font": "serif", "title": ("Publicación", "Post"), "pieces": [
        {"layout": "titular", "eyebrow": ("Novedad", "New"), "title": ("Una idea clara vale más que diez", "One clear idea beats ten"), "subtitle": ("Cámbiala por la tuya.", "Swap it for your own."), "cta": ("Ver más", "See more"), "footer": "@tunombre"}]},
    "historia": {"format": "historia", "palette": "coral", "font": "sans", "title": ("Historia", "Story"), "pieces": [
        {"layout": "lista", "eyebrow": ("Guía rápida", "Quick guide"), "title": ("Tres pasos para empezar", "Three steps to start"), "details": [("Elige un objetivo", "Choose a goal"), ("Reserva veinte minutos", "Set aside twenty minutes"), ("Repítelo cada día", "Repeat it every day")], "footer": "@tunombre"}]},
    "cartel": {"format": "cartel", "palette": "noche", "font": "serif", "title": ("Cartel", "Poster"), "pieces": [
        {"layout": "evento", "eyebrow": ("En directo", "Live"), "title": ("Noche de jazz", "Jazz night"), "subtitle": ("Cuarteto y jam abierta", "Quartet and open jam"), "details": [("Viernes 14 de mayo", "Friday 14 May"), ("21:30 h", "9:30 pm"), ("Sala Principal", "Main Hall")], "footer": ("Entrada libre hasta completar aforo", "Free entry while places last")}]},
    "tarjeta": {"format": "tarjeta", "palette": "papel", "font": "serif", "title": ("Tarjeta", "Card"), "pieces": [
        {"layout": "centrado", "eyebrow": ("Te invitamos", "You are invited"), "title": ("Cena de verano", "Summer dinner"), "subtitle": ("Sábado 21 de junio, 20:00 h", "Saturday 21 June, 8 pm")}]},
}

BOARD = {
    "mapa": {"title": ("Mapa mental", "Mind map"), "layout": "mapa", "groups": [], "notes": [
        _nota(1, ("Idea principal", "Main idea")), _nota(2, ("Quién lo necesita", "Who needs it")), _nota(3, ("Qué resuelve", "What it solves")), _nota(4, ("Cómo se hace", "How it is done")), _nota(5, ("Qué puede fallar", "What can go wrong")),
        _nota(6, ("Estudiantes", "Students")), _nota(7, ("Equipos pequeños", "Small teams")), _nota(8, ("Ahorra tiempo", "Saves time")), _nota(9, ("Primera versión", "First version")), _nota(10, ("Falta de datos", "Lack of data"))],
        "links": [{"from": a, "to": b, "label": ""} for a, b in ((1, 2), (1, 3), (1, 4), (1, 5), (2, 6), (2, 7), (3, 8), (4, 9), (5, 10))]},
    "flujo": {"title": ("Diagrama de flujo", "Flowchart"), "layout": "flujo", "groups": [], "notes": [
        _nota(1, ("Llega una solicitud", "A request arrives"), 0, "inicio_fin"), _nota(2, ("Revisar los datos", "Check the details"), 0, "paso"), _nota(3, ("¿Está completa?", "Is it complete?"), 0, "decision"),
        _nota(4, ("Pedir lo que falta", "Ask for what is missing"), 0, "paso"), _nota(5, ("Aprobar", "Approve"), 0, "paso"), _nota(6, ("Avisar al cliente", "Tell the customer"), 0, "inicio_fin")],
        "links": [{"from": 1, "to": 2, "label": ""}, {"from": 2, "to": 3, "label": ""}, {"from": 3, "to": 4, "label": "No"}, {"from": 3, "to": 5, "label": ("Sí", "Yes")}, {"from": 5, "to": 6, "label": ""}]},
    "tablero": {"title": ("Tablero de tareas", "Task board"), "layout": "columnas", "groups": [("Por hacer", "To do"), ("En curso", "In progress"), ("Hecho", "Done")], "notes": [
        _nota(1, ("Preparar la demo", "Prepare the demo"), 1), _nota(2, ("Escribir la guía", "Write the guide"), 1), _nota(3, ("Reservar la sala", "Book the room"), 1), _nota(4, ("Diseñar la portada", "Design the cover"), 2),
        _nota(5, ("Revisar textos", "Review the copy"), 2), _nota(6, ("Elegir fecha", "Choose a date"), 3), _nota(7, ("Lista de invitados", "Guest list"), 3)], "links": []},
    "retro": {"title": ("Retrospectiva", "Retrospective"), "layout": "columnas", "groups": [("Qué fue bien", "What went well"), ("Qué mejorar", "What to improve"), ("Qué probamos", "What we will try")], "notes": [
        _nota(1, ("Entregamos a tiempo", "We delivered on time"), 1), _nota(2, ("Buena comunicación", "Good communication"), 1), _nota(3, ("Demasiadas reuniones", "Too many meetings"), 2),
        _nota(4, ("Pruebas al final", "Testing left to the end"), 2), _nota(5, ("Un día sin reuniones", "One day without meetings"), 3), _nota(6, ("Probar cada cambio", "Test every change"), 3)], "links": []},
}

_CSS = ("*{box-sizing:border-box}body{margin:0;font:16px/1.6 system-ui,sans-serif;color:#23201c;background:#f6f1e7}main{max-width:60rem;margin:auto;padding:clamp(1.5rem,5vw,4rem)}"
        "h1{font:600 clamp(2.2rem,6vw,4rem)/1.05 Georgia,serif;letter-spacing:-.02em;margin:0 0 1rem}h2{font:600 1.4rem/1.2 Georgia,serif}a,button{font:inherit}"
        "button,.b{display:inline-block;border:0;border-radius:999px;background:#b4552d;color:#fff;padding:.7rem 1.3rem;text-decoration:none;cursor:pointer}"
        "button:focus-visible,.b:focus-visible,input:focus-visible{outline:3px solid #23201c;outline-offset:2px}.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));gap:1rem;margin:2.5rem 0}"
        ".c{background:#fffaf0;border:1px solid #e2d6c0;border-radius:18px;padding:1.3rem}input{width:100%;font:inherit;padding:.65rem .8rem;border:1px solid #cbbda3;border-radius:12px;background:#fff}")


def _pagina(titulo: str, cuerpo: str, css: str = "") -> str:
    return f"<!doctype html><html><head><title>{titulo}</title><style>{_CSS}{css}</style></head><body><main>{cuerpo}</main></body></html>"


PAGE = {
    "presentacion": tuple(_pagina(n, f"<h1>{h}</h1><p style='max-width:38rem;font-size:1.2rem'>{p}</p><p><a class='b' href='#mas'>{b}</a></p><section class='g' id='mas'>"
                                  + "".join(f"<article class='c'><h2>{x}</h2><p>{y}</p></article>" for x, y in cs) + "</section>")
                          for n, h, p, b, cs in (
        ("Página de presentación", "Cuenta qué haces en una frase", "Aquí va la explicación corta: para quién es, qué cambia y por qué merece la pena.", "Saber más",
         (("Rápido", "Explica la primera ventaja con un ejemplo."), ("Privado", "Explica la segunda y qué la hace distinta."), ("Sencillo", "Termina con lo que se nota el primer día."))),
        ("Landing page", "Say what you do in one sentence", "The short explanation goes here: who it is for, what changes and why it is worth it.", "Learn more",
         (("Fast", "Explain the first benefit with an example."), ("Private", "Explain the second and what sets it apart."), ("Simple", "End with what people notice on day one."))))),
    "calculadora": tuple(_pagina(n, f"<h1>{n}</h1><section class='c' style='display:grid;gap:1rem;max-width:26rem'><label>{a}<input id='t' type='number' min='0' value='84'></label>"
                                 f"<label>{b}<input id='n' type='number' min='1' value='4'></label><label>{c}<input id='p' type='number' min='0' value='5'></label><p aria-live='polite' style='font-size:1.4rem;margin:0'>{d} <b id='r'></b></p></section>"
                                 "<script>var q=function(i){return document.getElementById(i)};function f(){var t=+q('t').value||0,n=Math.max(1,+q('n').value||1),p=+q('p').value||0;q('r').textContent=(t*(1+p/100)/n).toFixed(2)+' €'}"
                                 "['t','n','p'].forEach(function(i){q(i).addEventListener('input',f)});f()</script>")
                         for n, a, b, c, d in (("Dividir la cuenta", "Total (€)", "Personas", "Propina (%)", "Cada persona paga"), ("Split the bill", "Total (€)", "People", "Tip (%)", "Each person pays"))),
    "temporizador": tuple(_pagina(n, f"<section style='text-align:center'><h1>{n}</h1><p id='v' role='timer' style='font:600 clamp(4rem,20vw,9rem)/1 Georgia,serif;margin:2rem 0;font-variant-numeric:tabular-nums'>25:00</p>"
                                  f"<button id='b' data-a='{a}' data-b='{b}'>{a}</button> <button id='z' style='background:#e9dfcd;color:#23201c'>{c}</button></section>"
                                  "<script>var s=1500,k=null,q=function(i){return document.getElementById(i)};function p(){q('v').textContent=('0'+Math.floor(s/60)).slice(-2)+':'+('0'+s%60).slice(-2);q('b').textContent=k?q('b').dataset.b:q('b').dataset.a}"
                                  "function x(){clearInterval(k);k=null}q('b').addEventListener('click',function(){if(k)x();else if(s>0)k=setInterval(function(){s-=1;if(s<=0){s=0;x()}p()},1000);p()});"
                                  "q('z').addEventListener('click',function(){x();s=1500;p()});p()</script>")
                          for n, a, b, c in (("Concentración", "Empezar", "Pausar", "Reiniciar"), ("Focus timer", "Start", "Pause", "Reset"))),
    "cuestionario": tuple(_pagina(n, f"<h1>{n}</h1><section class='c'><h2 id='p'></h2><div id='o' style='display:grid;gap:.6rem'></div><p id='r' aria-live='polite'></p><button id='s'>{sig}</button></section>"
                                  f"<script>var P={json.dumps(pr, ensure_ascii=False)},i=0,ok=0,q=function(x){{return document.getElementById(x)}};"
                                  "function m(){var d=P[i];q('p').textContent=d[0];q('r').textContent='';q('s').hidden=true;q('o').textContent='';d[1].forEach(function(t,n){var b=document.createElement('button');b.textContent=t;"
                                  "b.style.cssText='background:#e9dfcd;color:#23201c;border-radius:12px;text-align:left';b.addEventListener('click',function(){if(!q('s').hidden)return;var si=n===d[2];if(si)ok++;"
                                  f"b.style.background=si?'#bfe3cf':'#f2bfae';q('r').textContent=si?'{bien}':'{mal} '+d[1][d[2]];q('s').hidden=false}});q('o').appendChild(b)}})}}"
                                  f"q('s').addEventListener('click',function(){{i++;if(i<P.length)m();else{{q('p').textContent='{fin} '+ok+'/'+P.length;q('o').textContent='';q('r').textContent='';q('s').hidden=true}}}});m()</script>")
                          for n, sig, bien, mal, fin, pr in (
        ("Cuestionario", "Siguiente", "¡Correcto!", "La respuesta era:", "Aciertos:", [["¿Cuál es el planeta más grande?", ["Marte", "Júpiter", "Venus"], 1], ["¿Cuántos bits tiene un byte?", ["4", "8", "16"], 1], ["¿Qué gas respiramos sobre todo?", ["Nitrógeno", "Oxígeno", "Helio"], 0]]),
        ("Quiz", "Next", "Correct!", "The answer was:", "Score:", [["Which is the largest planet?", ["Mars", "Jupiter", "Venus"], 1], ["How many bits are in a byte?", ["4", "8", "16"], 1], ["Which gas do we mostly breathe?", ["Nitrogen", "Oxygen", "Helium"], 0]]))),
}

SAMPLES: dict[str, dict] = {"docs": DOCS, "slides": SLIDES, "sheet": SHEET, "data": DATA, "design": DESIGN, "whiteboard": BOARD, "page": PAGE}
_BUILD = {"docs": text.docs_build, "slides": text.slides_build, "sheet": grid.sheet_build, "design": design.build, "whiteboard": board.build, "page": page.build}


def ids(kind: str) -> list[str]:
    return list(SAMPLES.get(kind, {}))


@lru_cache(maxsize=128)
def _build(kind: str, sid: str, i: int) -> str:
    from app.artifacts import kinds
    if sid not in SAMPLES.get(kind, {}):
        raise ValueError(f"no hay ninguna muestra «{sid}» para {kind}")
    d = _t(SAMPLES[kind][sid], i)
    if kind == "data":
        nombre, csv_, _ = grid.dataset_csv(json.dumps(d, ensure_ascii=False))
        w = [{"id": f"w{n}", "kind": k, "title": ti, "sql": sql.format(*d["columns"])} for n, (k, ti, sql) in enumerate(d["widgets"], 1)]
        c, titulo = {"source": f"datos/{nombre}.csv", "widgets": w}, d["title"]
    else:
        job = Job(kind, "create", "", kinds.get(kind).empty(), "", final=True)
        built = _BUILD[kind](job, d if isinstance(d, str) else json.dumps(d, ensure_ascii=False), False)
        c, titulo, csv_ = built.content, built.title, ""
    return json.dumps({"id": sid, "title": titulo, "content": kinds.get(kind).validate(c), "csv": csv_}, ensure_ascii=False)


def get(kind: str, sid: str, lang: str = "es") -> dict:
    """{id, title, content, csv} de una muestra. `csv`: la tabla que hay que guardar junto al panel de datos. ValueError si no existe."""
    return json.loads(_build(kind, sid, 0 if str(lang)[:2] in SPANISH else 1))


def catalog(kind: str, lang: str = "es") -> list[dict]:
    return [{k: v for k, v in get(kind, s, lang).items() if k != "csv"} for s in ids(kind)]
