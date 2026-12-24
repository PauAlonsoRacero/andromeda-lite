"""agent/progress.py — parada por progreso nulo (NOPROG, 30-nov). `loop.py` la llama con UNA línea tras cada ronda de herramientas.

Qué cubre: el detector de repeticiones (budget.RepetitionDetector) solo ve la MISMA llamada con los MISMOS argumentos o la misma
herramienta FALLANDO. Un modelo pequeño que varía los argumentos («foo», «Foo», «foo()», otra carpeta…) y recibe siempre «Sin
resultados» o el mismo contenido no fallaba ni repetía: llegaba al tope de rondas (15 en chat, 25 en Code) gastando contexto.
Los bucles sin cota son un fallo documentado (IAL-Scan, arXiv 2607.01641: 68 bucles infinitos confirmados en 47 proyectos) y la
parada por estancamiento del contenido ahorra tokens sin perder calidad (arXiv 2606.27009: −38 % de tokens, ΔIS −0,004 n.s.).

Política (umbrales = hipótesis en budget.py; solo resultados correctos, los errores son del detector de fallos): 2 rondas seguidas sin nada nuevo → aviso al modelo (junto al último resultado) y
evento `loop_warning` kind `no_progress`; 4 → la ÚNICA replanificación de la tarea (15.1) si queda; si no, parada `no_progress`.
"""
from __future__ import annotations

from app.agent import budget


def check(loop, resultados: list[tuple[str, str]], hints: dict[str, str], rnd: int):
    """None para seguir; un AgentResult si hay que parar. Puede añadir un aviso en `hints` (por nombre de herramienta)."""
    observe = getattr(loop.detector, "observe_round", None)
    if observe is None or not resultados:                       # detector sustituido por uno antiguo: sin cambios
        return None
    # Los errores no cuentan (ni como progreso ni como estancamiento): de eso se ocupa el detector de fallos seguidos, que además
    # bloquea la herramienta rota al replanificar. Una ronda solo con errores es neutra.
    utiles = [(n, r) for n, r in resultados if not str(r).startswith(("Error:", "Error inesperado"))]
    nivel = observe(utiles)
    if not utiles:
        return None
    nombre = utiles[-1][0]
    if nivel == "stop":
        if loop._begin_replan("no_progress", nombre, rnd):
            return None
        return loop._stop("no_progress", rnd, detail=nombre)
    if nivel == "warn":
        hints[nombre] = budget.WARN_NO_PROGRESS.format(n=loop.detector._stale)
        loop._emit(type="loop_warning", name=nombre, kind="no_progress")
    return None
