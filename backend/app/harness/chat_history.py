"""Qué parte de la conversación previa entra en el mensaje al modelo: lo reciente entero y un resumen de lo demás."""
from __future__ import annotations

import re
from collections.abc import Callable

_TITULO_HISTORIAL = "HISTORIAL:\n"
_RESUMEN_TOKENS = 380            # sitio para el resumen de lo que no entra entero (900 caracteres + su título)
_SISTEMA_TOKENS = 1300           # instrucciones del sistema habituales, que van aparte de este texto


def _linea_turno(t: dict) -> str:
    return f"{'Usuario' if t.get('role') == 'user' else 'Asistente'}: {t['content']}"


def _tokens_historial(parts, context_window: int) -> int:
    """Tokens para la conversación previa: el tope de su bloque, sin comerse el sitio del mensaje ni el de la respuesta."""
    from app.core.budget import ContextBudget, estimate
    num_ctx = int(parts.meta.get("num_ctx") or 0)
    if not num_ctx:
        return max(400, context_window * 220)
    modelo = parts.meta.get("model", "")
    usados = parts._usados(modelo)
    topes = ContextBudget(num_ctx, modelo).caps(usados)
    otros = sum(min(n, topes[b]) for b, n in usados.items() if b != "historial")
    libre = num_ctx - topes["respuesta"] - _SISTEMA_TOKENS - otros - estimate(parts.message, modelo)
    return min(topes["historial"], max(400, libre))


def _turnos_que_caben(turnos: list[dict], tope: int, modelo: str) -> list[dict]:
    """Los turnos más recientes que entran ENTEROS. Si ni el último cabe, va ese con el principio y el final."""
    from app.core.budget import estimate, kind_of, ratio

    def coste(ts: list[dict]) -> int:
        return estimate(_TITULO_HISTORIAL + "\n".join(map(_linea_turno, ts)), modelo)

    if not turnos or coste(turnos) <= tope:
        return turnos
    hueco = max(tope // 2, tope - _RESUMEN_TOKENS)
    dentro: list[dict] = []
    for t in reversed(turnos):
        if coste([t, *dentro]) > hueco:
            break
        dentro.insert(0, t)
    if dentro:
        return dentro
    ultimo = turnos[-1]
    texto = ultimo["content"]
    n = max(200, int(hueco * ratio(modelo, kind_of(texto)) * 0.8))
    return [{**ultimo, "content": f"{texto[:n * 2 // 3]}\n[… parte central omitida: no cabe …]\n{texto[-(n // 3):]}"}]


_VALLA = re.compile(r"(```.*?(?:```|$))", re.S)
_LLAMADA = re.compile(r"""<tool_call>.*?(?:</tool_call>|$)|\{"tool"\s*:.*?(?:\}\s*\}|$)""", re.S)


def _turno_literal(texto: str) -> str:
    """Un turno anterior tal cual, con su código. Solo se quitan las llamadas a herramientas y el contenido de los archivos
    guardados, que llega aparte y al día."""
    t = re.sub(r"```andromeda:write\s+path=\"([^\"]+)\".*?(```|$)",
               lambda m: f"[guardó el archivo {m.group(1)}]", texto, flags=re.S)
    trozos = _VALLA.split(t)
    trozos[::2] = [_LLAMADA.sub("", x) for x in trozos[::2]]        # los impares son bloques de código: no se tocan
    return re.sub(r"\n{3,}", "\n\n", "".join(trozos)).strip()


def fit_history(parts, history: list[dict], context_window: int, resumir: Callable[[str], str]) -> None:
    """Escribe `parts.history`. `resumir` acorta los turnos que solo entran en el resumen."""
    from app.context.compaction import _extractive_summary
    turnos = [{"role": m.get("role"), "content": _turno_literal(str(m.get("content") or ""))} for m in history]
    turnos = [t for t in turnos if t["content"]]
    modelo = parts.meta.get("model", "")
    enteros = _turnos_que_caben(turnos[-context_window:], _tokens_historial(parts, context_window), modelo)
    viejos = turnos[:len(turnos) - len(enteros)]
    trozos = []
    if viejos:
        parts.meta["context_compacted"] = True
        resumen = _extractive_summary([{**t, "content": resumir(t["content"])} for t in viejos])
        if resumen:
            trozos.append(f"[Resumen de {len(viejos)} mensajes anteriores]\n{resumen}")
    trozos += [_linea_turno(t) for t in enteros]
    if trozos:
        parts.history = _TITULO_HISTORIAL + "\n".join(trozos)
