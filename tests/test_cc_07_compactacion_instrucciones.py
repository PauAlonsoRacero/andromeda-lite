"""CC-07: «Al compactar, conserva…» con tope, instrucciones vigentes tras tres compactaciones y bucle de compactación detenido."""
import asyncio

from app.context import compact as C
from app.context import compact_notes as N

INSTR = ("Eres Andromeda.\nSiempre responde en castellano.\n"
         "- Al compactar, conserva la lista de archivos tocados y los criterios de aceptación.\n"
         "When compacting, keep the exact test command.\nNunca borres migraciones.\n")


def _msgs(n, tag):
    ms = [{"role": "user", "content": f"[{tag}] sigue con la tarea de pagos"}]
    for i in range(n):
        ms.append({"role": "assistant", "content": f"{tag} paso {i} " + "x" * 80})
        ms.append({"role": "user", "content": f"{tag} ok {i} " + "y" * 80})
    return ms


async def _summ(prev, new):
    return "resumen " + str(len(new))


def run(c):
    return asyncio.run(c)


def test_notas_extraidas_y_acotadas():
    notas, dropped = N.extract_notes([INSTR])
    assert notas == ["conserva la lista de archivos tocados y los criterios de aceptación.", "keep the exact test command."] and dropped == 0
    muchas = "\n".join(f"Al compactar, conserva la regla {i} " + "z" * 400 for i in range(20))
    n2, d2 = N.extract_notes([muchas])
    assert len(n2) <= N.MAX_NOTES and sum(len(x) for x in n2) <= N.TOTAL_CHARS and all(len(x) <= N.NOTE_CHARS for x in n2) and d2 > 0
    assert N.extract_notes(["Al compactar resume todo", "Nunca compactes sin avisar"]) == ([], 0)         # sin verbo conserva/keep no es nota


def test_tras_tres_compactaciones_las_instrucciones_siguen_vigentes():
    head = [{"role": "system", "content": INSTR}]
    ms = head + _msgs(14, "A")
    profundidades = []
    for ronda in range(3):
        ms, info = run(C.compact_messages(ms, store=None, conv="c", keep_recent=4, summarizer=_summ))
        assert info["compacted"] and info["compaction_notes"] == 2
        profundidades.append(info["depth"])
        ms = ms + _msgs(10, f"R{ronda}")                                  # la conversación sigue creciendo entre compactaciones
    ms, info = run(C.compact_messages(ms, store=None, conv="c", keep_recent=4, summarizer=_summ))
    profundidades.append(info["depth"])
    assert profundidades == [1, 2, 3, 4]
    assert ms[0]["content"] == INSTR                                       # la instrucción de sistema sigue intacta
    bloques = [m for m in ms if C.SUMMARY_MARK in str(m["content"]) and m["role"] == "system"]
    assert len(bloques) == 1                                              # un solo bloque (rollup), no se apilan
    b = bloques[0]["content"]
    assert N.NOTES_HEADER in b and "criterios de aceptación" in b and "keep the exact test command" in b
    assert "Tarea original" in b and "[A] sigue con la tarea de pagos" in b


def test_nota_arrastrada_si_las_instrucciones_ya_no_estan_a_la_vista():
    ms = [{"role": "system", "content": INSTR}] + _msgs(12, "A")
    ms, _ = run(C.compact_messages(ms, store=None, conv="c", keep_recent=4, summarizer=_summ))
    sin = [m for m in ms if m["role"] != "system" or C.SUMMARY_MARK in str(m["content"])]                # se quita la instrucción de la cabeza
    sin = sin[:0] + [{"role": "system", "content": "otra cosa sin reglas"}] + sin + _msgs(12, "B")
    out, info = run(C.compact_messages(sin, store=None, conv="c", keep_recent=4, summarizer=_summ))
    assert info["compacted"] and "criterios de aceptación" in next(m for m in out if C.SUMMARY_MARK in str(m["content"]))["content"]


def test_parse_ignora_notas_en_directivas_y_no_las_mezcla():
    texto = C._assemble(f"{C.SUMMARY_MARK}\n(derivado, compactación nº 2)", "r", "", "tarea", ["siempre x"], notas=["conserva y"])
    d = C.parse_summary_block(texto)
    assert d["notes"] == ["conserva y"] and d["pinned"] == ["siempre x"] and d["task"] == "tarea" and d["depth"] == 2


def test_el_bucle_de_compactacion_se_detiene_sin_progreso():
    # un resumen que no es menor que lo que sustituye no se adopta y se marca `no_progress` (el bucle cuenta hasta MAX_COMPACTIONS y para)
    from app.agent.loop import MAX_COMPACTIONS
    assert MAX_COMPACTIONS == 3
    ms = [{"role": "system", "content": "s"}] + [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}] * 6
    async def largo(prev, new):
        return "z" * 1700
    out, info = run(C.compact_messages(ms, store=None, conv="c", keep_recent=2, summarizer=largo))
    assert info["compacted"] and info["no_progress"] is True
