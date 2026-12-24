"""edit_apply.py — aplicador de ediciones TOLERANTE (maestro 1.2 §9.7.1).

Lo decisivo para que un modelo (sobre todo uno pequeño) edite bien no es el formato del diff sino un aplicador que perdone
errores de transcripción inocuos y NUNCA adivine cuando hay duda. Escalera de estrategias, de más estricta a más laxa:
  1. exact    coincidencia literal.
  2. eol      el archivo usa CRLF (o LF) y el modelo escribió el otro.
  3. ws       coincide línea a línea ignorando espacios al final y la sangría (tabuladores vs espacios); la sustitución se
              re-sangra con el estilo del archivo.
  4. fuzzy    ≥ 2 líneas, similitud ≥ 0,90 sobre texto normalizado, con ganador ÚNICO y margen ≥ 0,05 sobre el segundo.
Reglas que no se negocian: más de una coincidencia = error (salvo `all`; o se desambigua con `before`/`after`); sin coincidencia =
error con el candidato más parecido para que el modelo corrija; el resultado dice qué estrategia usó (honestidad en el aviso).
La idea (aplicador flexible > formato) viene de los informes públicos de Aider y de Diff-XYZ (ver 9.7.1 del maestro; contradictorios
entre sí); aquí no se copia código de nadie. El banco de 30 casos está en tests/test_edit_apply_phase9.py. La elección de formato POR
MODELO necesita el banco con modelos reales (1.1) y NO está hecha.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

FUZZY_MIN = 0.90
FUZZY_MARGIN = 0.05
MAX_FUZZY_LINES = 20000


class EditError(Exception):
    def __init__(self, msg: str, *, hint: str = "") -> None:
        super().__init__(msg + (f"\n{hint}" if hint else ""))
        self.hint = hint


@dataclass
class EditResult:
    text: str
    replaced: int
    strategy: str            # exact | eol | ws | fuzzy
    similarity: float = 1.0

    @property
    def tolerant(self) -> bool:
        return self.strategy != "exact"


# ── utilidades ───────────────────────────────────────────────────────────────────────────────────
def _eol(text: str) -> str:
    return "\r\n" if text.count("\r\n") > text.count("\n") - text.count("\r\n") and "\r\n" in text else "\n"


def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _norm(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip())


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def _reindent(repl_lines: list[str], find_lines: list[str], file_lines: list[str]) -> list[str]:
    """Pasa la sustitución del estilo de sangría del modelo al del archivo, aprendiendo la correspondencia línea a línea
    entre lo que el modelo escribió (`find_lines`) y lo que hay realmente (`file_lines`)."""
    mapping: dict[str, str] = {}
    for f, w in zip(find_lines, file_lines, strict=False):
        if f.strip() and _indent(f) not in mapping:
            mapping[_indent(f)] = _indent(w)
    if all(k == v for k, v in mapping.items()):
        return repl_lines
    tabs_file = any("\t" in v for v in mapping.values()) and not any(" " in v for v in mapping.values())
    spaces_find = any(k for k in mapping) and all("\t" not in k for k in mapping)
    tabs_find = any("\t" in k for k in mapping) and not any(" " in k for k in mapping)
    spaces_file = any(v for v in mapping.values()) and all("\t" not in v for v in mapping.values())
    ks = [len(k) for k in mapping if k]
    unit_find = min(ks) if ks else 4
    tab_unit = max(1, min((len(v) // max(1, k.count("\t")) for k, v in mapping.items() if k and v), default=4))

    def conv(extra: str) -> str:
        if tabs_file and spaces_find:
            return "\t" * (len(extra) // unit_find) + " " * (len(extra) % unit_find)
        if spaces_file and tabs_find:
            return extra.replace("\t", " " * tab_unit)
        return extra

    out = []
    for ln in repl_lines:
        if not ln.strip():
            out.append(ln)
            continue
        lw, body = _indent(ln), ln.lstrip(" \t")
        if lw in mapping:
            out.append(mapping[lw] + body)
            continue
        base = max((k for k in mapping if k and lw.startswith(k)), key=len, default="")
        if base:
            out.append(mapping[base] + conv(lw[len(base):]) + body)
        elif lw == "":
            out.append(body if "" not in mapping else mapping[""] + body)
        else:
            out.append(conv(lw) + body)
    return out


def _find_all(text: str, needle: str) -> list[int]:
    out, i = [], text.find(needle)
    while i != -1:
        out.append(i)
        i = text.find(needle, i + max(1, len(needle)))
    return out


def _choose(text: str, starts: list[int], needle_len: int, before: str, after: str) -> list[int]:
    """Desambigua entre varias coincidencias con el contexto anterior/posterior que dio el modelo."""
    if not (before or after) or len(starts) < 2:
        return starts
    keep = []
    for s in starts:
        ok = True
        if before and not text[:s].rstrip().endswith(before.rstrip()):
            ok = False
        if after and not text[s + needle_len:].lstrip().startswith(after.lstrip()):
            ok = False
        if ok:
            keep.append(s)
    return keep


def _closest(file_lines: list[str], find_lines: list[str]) -> str:
    """Pista para el modelo: el trozo del archivo más parecido a lo que buscaba, CON NÚMEROS DE LÍNEA y una línea de contexto
    (HARNESS-EVIDENCIA, 24-nov: edit_sin_coincidencia era de los fallos más frecuentes en Code; con el texto real delante el modelo
    corrige en la ronda siguiente en vez de releer el archivo). Archivo corto sin nada parecido: se muestra entero (numerado)."""
    n = len(find_lines)
    if not file_lines or n == 0:
        return ""
    target = "\n".join(_norm(x) for x in find_lines)
    best, best_i = 0.0, -1
    step = 1 if len(file_lines) <= 3000 else 3
    for i in range(0, max(1, len(file_lines) - n + 1), step):
        win = "\n".join(_norm(x) for x in file_lines[i:i + n])
        r = difflib.SequenceMatcher(None, target, win).quick_ratio()
        if r > best:
            best, best_i = r, i
    if best_i >= 0 and best >= 0.5 and best_i < len(file_lines):
        desde, hasta = max(0, best_i - 1), min(len(file_lines), best_i + max(n, 1) + 1)
        hasta = min(hasta, desde + 14)
        num = "\n".join(f"{k + 1:>4}| {file_lines[k]}" for k in range(desde, hasta))
        return (f"Lo más parecido (líneas {best_i + 1}–{min(best_i + n, len(file_lines))}, similitud {best:.0%}); copia el texto EXACTO "
                f"de aquí (sin los números ni «| ») en «find»:\n{num}")
    if len(file_lines) <= 40:
        num = "\n".join(f"{k + 1:>4}| {x}" for k, x in enumerate(file_lines))
        return f"Lo más parecido: nada se parece; el archivo completo ({len(file_lines)} líneas) es:\n{num}"
    return ""


# ── aplicador ────────────────────────────────────────────────────────────────────────────────────
_BOM = "\ufeff"


def apply_edit(text: str, find: str, repl: str, *, all: bool = False, before: str = "", after: str = "") -> EditResult:  # noqa: A002
    # AUD-FILES-03: un BOM UTF-8 al principio no es «espacio» para strip(): la línea 1 no casaba ignorando sangría y, al reescribir
    # por líneas, el BOM se perdía. Se aparta y se devuelve intacto.
    if text.startswith(_BOM) and not find.startswith(_BOM):
        r = _apply_edit(text[1:], find, repl, all=all, before=before, after=after)
        r.text = _BOM + r.text
        return r
    return _apply_edit(text, find, repl, all=all, before=before, after=after)


def _apply_edit(text: str, find: str, repl: str, *, all: bool = False, before: str = "", after: str = "") -> EditResult:  # noqa: A002
    if find == "":
        raise EditError("«find» no puede estar vacío")
    if find == repl:
        # AUDIT-TC-05 (26-nov: lfm2.5 repitió esta llamada 2 veces en pagina_basica): qué hacer en vez de repetirla
        raise EditError("«find» y «replace» son iguales: no hay nada que cambiar",
                        hint="Pon en «replace» el texto NUEVO (distinto de «find»). Si el cambio ya está hecho, no repitas la edición.")

    # 1 · exacto
    eol = _eol(text)
    starts = _choose(text, _find_all(text, find), len(find), before, after)
    if starts:
        # AUD-FILES-02: archivo CRLF y sustitución con «\n» sueltos → finales de línea mezclados. Se pasa al fin de línea del archivo.
        if eol == "\r\n" and "\n" in repl.replace("\r\n", ""):
            repl = repl.replace("\r\n", "\n").replace("\n", "\r\n")
        return _do_exact(text, find, repl, starts, all, "exact")

    # 2 · fin de línea
    f2, r2 = find.replace("\r\n", "\n").replace("\n", eol), repl.replace("\r\n", "\n").replace("\n", eol)
    if f2 != find:
        starts = _choose(text, _find_all(text, f2), len(f2), before, after)
        if starts:
            return _do_exact(text, f2, r2, starts, all, "eol")

    # 3 · espacios y sangría, línea a línea
    fl, tl = _lines(find), _lines(text)
    while fl and not fl[-1].strip():
        fl.pop()
    while fl and not fl[0].strip():
        fl.pop(0)
    if not fl:
        raise EditError("«find» solo contiene espacios en blanco")
    n = len(fl)
    key = [_norm(x) for x in fl]
    hits = [i for i in range(len(tl) - n + 1) if [_norm(x) for x in tl[i:i + n]] == key]
    if before or after:
        hits = [i for i in hits if _ctx_ok(tl, i, n, before, after)]
    if hits:
        return _do_lines(text, tl, hits, n, _lines(repl), fl, all, "ws", 1.0)

    # 4 · aproximado (conservador)
    if n >= 2 and len(tl) <= MAX_FUZZY_LINES:
        target = "\n".join(key)
        scored = []
        for i in range(len(tl) - n + 1):
            win = "\n".join(_norm(x) for x in tl[i:i + n])
            if difflib.SequenceMatcher(None, target, win).quick_ratio() < FUZZY_MIN:
                continue
            scored.append((difflib.SequenceMatcher(None, target, win).ratio(), i))
        scored.sort(reverse=True)
        if before or after:
            scored = [(r, i) for r, i in scored if _ctx_ok(tl, i, n, before, after)]
        if scored and scored[0][0] >= FUZZY_MIN:
            if len(scored) == 1 or scored[0][0] - scored[1][0] >= FUZZY_MARGIN or abs(scored[0][1] - scored[1][1]) < n:
                # (solapadas = la misma región desplazada una línea: no cuenta como segunda coincidencia)
                return _do_lines(text, tl, [scored[0][1]], n, _lines(repl), fl, False, "fuzzy", round(scored[0][0], 3))
            raise EditError("hay varios trozos casi iguales y no puedo elegir con seguridad",
                            hint="Añade más líneas de contexto o usa before/after para señalar cuál.")
    ya = _ya_aplicado(tl, repl)
    if ya:
        raise EditError("no se encontró el texto a reemplazar, pero el texto de «replace» YA está en el archivo "
                        f"(línea {ya}): el cambio parece ya hecho. No repitas la edición; vuelve a leer el archivo si dudas.",
                        hint=_closest(tl, fl))
    raise EditError("no se encontró el texto a reemplazar (ni siquiera ignorando espacios)", hint=_closest(tl, fl))


def _ya_aplicado(tl: list[str], repl: str) -> int:
    """AUDIT-TC-05: línea (1-based) donde ya está el texto de `replace` (ignorando espacios), o 0. Solo con un `replace` con algo de
    contenido (≥ 8 caracteres no blancos) y que aparezca UNA vez: un `replace` corto o repetido no prueba nada."""
    rl = [_norm(x) for x in _lines(repl)]
    while rl and not rl[-1]:
        rl.pop()
    while rl and not rl[0]:
        rl.pop(0)
    if not rl or len("".join(rl).replace(" ", "")) < 8:
        return 0
    n = len(rl)
    hits = [i for i in range(len(tl) - n + 1) if [_norm(x) for x in tl[i:i + n]] == rl]
    return hits[0] + 1 if len(hits) == 1 else 0


def _ctx_ok(tl: list[str], i: int, n: int, before: str, after: str) -> bool:
    if before:
        b = [x for x in _lines(before) if x.strip()]
        prev = [x for x in tl[:i] if x.strip()][-len(b):] if b else []
        if [_norm(x) for x in prev] != [_norm(x) for x in b]:
            return False
    if after:
        a = [x for x in _lines(after) if x.strip()]
        nxt = [x for x in tl[i + n:] if x.strip()][:len(a)] if a else []
        if [_norm(x) for x in nxt] != [_norm(x) for x in a]:
            return False
    return True


def _do_exact(text: str, find: str, repl: str, starts: list[int], all: bool, strategy: str) -> EditResult:  # noqa: A002
    if len(starts) > 1 and not all:
        raise EditError(f"el texto aparece {len(starts)} veces: añade contexto, usa before/after o all=true")
    if all:
        return EditResult(text.replace(find, repl) if len(starts) == len(_find_all(text, find)) else _replace_at(text, find, repl, starts),
                          len(starts), strategy)
    return EditResult(_replace_at(text, find, repl, starts[:1]), 1, strategy)


def _replace_at(text: str, find: str, repl: str, starts: list[int]) -> str:
    out, last = [], 0
    for s in sorted(starts):
        out.append(text[last:s]); out.append(repl); last = s + len(find)
    out.append(text[last:])
    return "".join(out)


def _do_lines(text: str, tl: list[str], hits: list[int], n: int, rl: list[str], fl: list[str], all: bool, strategy: str, sim: float) -> EditResult:  # noqa: A002
    if len(hits) > 1 and not all:
        raise EditError(f"el texto aparece {len(hits)} veces (ignorando espacios): añade contexto, usa before/after o all=true")
    eol = _eol(text)
    chosen = hits if all else hits[:1]
    # reemplazo de atrás hacia delante para no desplazar los índices
    for i in sorted(chosen, reverse=True):
        new = _reindent(rl, fl, tl[i:i + n])
        tl[i:i + n] = new
    ends_nl = text.endswith(("\n", "\r\n"))
    out = eol.join(tl)
    if ends_nl and not out.endswith(eol):
        out += eol
    return EditResult(out, len(chosen), strategy, sim)


# ── formato SEARCH/REPLACE (para modelos que lo emiten en vez de llamar a una herramienta) ───────────
_BLOCK = re.compile(r"<{5,9} SEARCH\r?\n(.*?)\r?\n?={5,9}\r?\n(.*?)\r?\n?>{5,9} REPLACE", re.S)


def parse_search_replace(text: str) -> list[tuple[str, str]]:
    """Extrae los pares (buscar, reemplazar) de bloques `<<<<<<< SEARCH … ======= … >>>>>>> REPLACE`."""
    return [(m.group(1), m.group(2)) for m in _BLOCK.finditer(text or "")]


def apply_blocks(text: str, blocks: list[tuple[str, str]]) -> tuple[str, list[EditResult]]:
    """Aplica en orden; si uno falla, ninguno se aplica (todo o nada)."""
    res, cur = [], text
    for find, repl in blocks:
        r = apply_edit(cur, find, repl)
        res.append(r)
        cur = r.text
    return cur, res
