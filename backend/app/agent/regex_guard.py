"""agent/regex_guard.py — validación de regex derivadas del modelo (ReDoS, auditoría 3-dic #1).

`re` no tiene tope de tiempo ni libera el GIL: un patrón como `(a+)+$` congela el proceso. Se rechazan los patrones que
pueden explotar (cuantificador sin tope dentro de otro cuantificador, con o sin ramas) y se limitan longitud de patrón y de
línea. No es un motor con tope de tiempo: es una validación previa conservadora."""
from __future__ import annotations

import re

MAX_PATTERN = 200
MAX_LINE = 2000
_BIG = 1          # repetición con máximo > 1 (o ilimitado) = cuantificador «real»


def _parser():
    try:
        import re._parser as p          # type: ignore[import-not-found]  # Python ≥ 3.11
    except ImportError:                  # pragma: no cover
        import sre_parse as p            # type: ignore[no-redef]
    return p


_REP = ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")


def _es_rep(op, p) -> bool:
    return any(op is getattr(p, n, object()) for n in _REP)


def _hijos(op, av, p):
    if op is p.SUBPATTERN:
        yield av[-1]
    elif op is p.BRANCH:
        yield from av[1]
    elif _es_rep(op, p):
        yield av[2]
    elif op in (p.ASSERT, p.ASSERT_NOT):
        yield av[1]


def _tiene_repeticion(sub, p) -> bool:
    for op, av in sub:
        if _es_rep(op, p) and av[1] > _BIG:
            return True
        if any(_tiene_repeticion(c, p) for c in _hijos(op, av, p)):
            return True
    return False


def _rama_ambigua(sub, p) -> bool:
    """Alternativas con el mismo primer elemento dentro de una repetición: `(a|a)*`, `(a|aa)+` (explosión exponencial)."""
    for op, av in sub:
        if op is p.BRANCH:
            primeros = [list(r)[0] if len(r) else None for r in av[1]]
            if len(primeros) != len({repr(x) for x in primeros}):
                return True
    return False


def _anidada(sub, p, en_rep: bool = False) -> bool:
    for op, av in sub:
        if _es_rep(op, p) and av[1] > _BIG:
            if _tiene_repeticion(av[2], p) or _anidada_rama(av[2], p):
                return True
        for child in _hijos(op, av, p):
            if _anidada(child, p):
                return True
    return False


def _anidada_rama(sub, p) -> bool:
    if _rama_ambigua(sub, p):
        return True
    for op, av in sub:
        if op is p.SUBPATTERN and _anidada_rama(av[-1], p):
            return True
    return False


def check_pattern(pattern: str) -> str | None:
    """Motivo para rechazar `pattern`, o None si es aceptable."""
    if len(pattern) > MAX_PATTERN:
        return f"patrón demasiado largo (máx. {MAX_PATTERN} caracteres)"
    p = _parser()
    try:
        tree = p.parse(pattern, re.I)
    except re.error as e:
        return f"patrón inválido: {e}"
    except RecursionError:
        return "patrón demasiado anidado"
    if _anidada(tree, p):
        return "patrón rechazado: cuantificadores anidados (riesgo de bloqueo); simplifícalo"
    return None
