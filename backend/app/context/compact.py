"""compact.py — ahorro de contexto en el orden de §4.3-6, resumen incremental guardado (F11) y reanclaje (§4.3-7).

Orden de ahorro (como Claude Code: primero se limpian salidas viejas de herramientas, luego se resume, solo al final se descarta):
  ① `clear_old_tool_results`  → cada resultado antiguo queda en UNA línea («read_file a.py → 120 líneas…»).
  ② `compact_messages`        → el historial antiguo se resume; el resumen es INCREMENTAL y se guarda por conversación:
                                solo se recalcula sobre los mensajes nuevos y se invalida si cambia algo de lo ya resumido.
  ③ descartar                 → lo hace `layers.trim_history` si aún no cabe (no se toca aquí).

Tras compactar se reinyectan las instrucciones vigentes y el plan (`anchor_message`): lo que solo vive en la conversación
se perdería con el resumen.

AND-80/81/82/75 (compactación unificada, de menor a mayor coste; los umbrales se DERIVAN de la ventana detectada, `derive_policy`):
  ⓪ no cargar de más (spill/AND-13, fuera de aquí)  ① enmascarar observaciones antiguas, con ID de artefacto recuperable
  ② limpiar bloques voluminosos (solo con artefacto)  ③ volcar a memoria (agent/memory_tools.flush_observations)
  ④ resumir como último recurso: ROLLUP recursivo sobre el resumen previo + registro append-only regenerable (`SummaryStore.log`).
`ClearGovernor` aplica ahorro mínimo e histéresis/agrupación (una rotura de prefijo KV por lote, no una por turno).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

CLEARED_MARK = "resultado antiguo omitido"
SUMMARY_MARK = "[Resumen de la conversación hasta aquí]"
SUMMARY_MAX_CHARS = 1800
RESULTS_HEADER = "Resultados de las herramientas:"
# Mensajes de sistema DEL CUERPO que no se pueden perder al resumir (skill activa, reglas con alcance cargadas).
KEEP_PREFIXES = ("[Skill activa:", "Regla del proyecto")
EDITOR_MARK = "eliminado para ahorrar contexto"          # marcador del ContextEditor (config/context.yaml): mismo concepto, se reconoce
BLOCK_MARK = "bloque voluminoso recortado"                # capa 2 (AND-80)
MASKED_MARKS = (CLEARED_MARK, EDITOR_MARK, BLOCK_MARK, "[resultado sustituido]", "[lectura obsoleta]")   # + CTX-15D-1 (supersede.py)
TASK_HEADER = "Tarea original (literal):"
PINNED_HEADER = "Instrucciones del usuario que siguen vigentes (literal):"
REPAIR_HEADER = "Datos que no deben perderse (literal):"
TASK_CHARS = 600
# R1: resumen AMORTIZADO. Mientras la cola literal posterior al último corte guardado no supere (1 + REUSE_SLACK) × el presupuesto de
# recientes, se reutiliza ese corte y ese resumen (sin llamada al modelo y con el prefijo KV intacto); solo al superarlo se resume de nuevo.
REUSE_SLACK = 1.0                                   # R1 tuning (4-dic): más holgura = menos resúmenes y menos rupturas de prefijo
# id de artefacto persistente (mcp/spill.store_artifact): `artifact_id="x-1a2b3c4d"`, `read_tool_result(id="…")` o `tool-output/x-1a2b3c4d.txt`
ARTIFACT_REF = re.compile(r'(?:artifact_id="|read_tool_result\(id="|tool-output/)([A-Za-z0-9_]{1,40}-[0-9a-f]{8})')
Archive = Callable[[str, str], "str | None"]               # (herramienta, texto) → artifact_id | None (guarda SIN secretos)


def find_artifact_id(content: str) -> str | None:
    """ID de artefacto ya presente en un resultado (copia persistente del recorte o del desbordamiento); None si no hay."""
    m = ARTIFACT_REF.search(content or "")
    return m.group(1) if m else None


# ── umbrales derivados de la ventana (sin valores por modelo) ───────────────
# Fracciones de num_ctx: HIPÓTESIS a calibrar con eval/context (como CTX_FRACTION de mcp/spill.py), no medidas. Los suelos evitan
# que una ventana pequeña degenere en limpiar por nada.
FR_MIN_RESULT, FR_MIN_SAVING, FR_REGROW, FR_BIG_BLOCK = 0.004, 0.02, 0.05, 0.06
FLOOR_MIN_RESULT, FLOOR_MIN_SAVING, FLOOR_REGROW, FLOOR_BIG_BLOCK = 50, 64, 128, 300


@dataclass(frozen=True)
class ClearPolicy:
    keep_last: int            # resultados de herramientas recientes que NUNCA se enmascaran
    protect_messages: int     # últimos mensajes que la capa 2 no toca
    min_result_tokens: int    # un resultado más pequeño no compensa enmascararlo
    min_saving_tokens: int    # si la limpieza ahorra menos, NO se aplica (romper el prefijo KV para nada no compensa)
    regrow_tokens: int        # histéresis: tras limpiar, no se vuelve a limpiar hasta que el contexto crezca esto (agrupa limpiezas)
    big_block_tokens: int     # capa 2: bloque «voluminoso»
    keep_errors: bool = True  # E14: la traza de un error se queda (sin ella el modelo lo repite); solo cede ante un desbordamiento


def derive_policy(num_ctx: int, *, keep_last: int = 2, protect_messages: int = 4) -> ClearPolicy:
    n = max(int(num_ctx or 0), 1)
    return ClearPolicy(keep_last=max(0, keep_last), protect_messages=max(1, protect_messages),
                       min_result_tokens=max(FLOOR_MIN_RESULT, int(n * FR_MIN_RESULT)),
                       min_saving_tokens=max(FLOOR_MIN_SAVING, int(n * FR_MIN_SAVING)),
                       regrow_tokens=max(FLOOR_REGROW, int(n * FR_REGROW)),
                       big_block_tokens=max(FLOOR_BIG_BLOCK, int(n * FR_BIG_BLOCK)))


class ClearGovernor:
    """AND-81: histéresis. Tras una limpieza el contexto queda en `last_after`; hasta que no crece `regrow_tokens` no se limpia otra
    vez, así las roturas de prefijo (caché KV) llegan en lotes. El desbordamiento real (`_force_compact`) no pasa por aquí."""

    def __init__(self, policy: ClearPolicy):
        self.policy, self.last_after, self.clears = policy, None, 0

    def due(self, current_tokens: int) -> bool:
        return self.last_after is None or current_tokens >= self.last_after + self.policy.regrow_tokens

    def record(self, after_tokens: int) -> None:
        self.last_after, self.clears = int(after_tokens), self.clears + 1


# ── ① limpiar resultados viejos ─────────────────────────────────────────────
def _one_line(name: str, args: dict | None, content: str, aid: str | None = None) -> str:
    arg = ""
    if isinstance(args, dict) and args:
        v = args.get("path") or args.get("query") or args.get("url") or args.get("pattern") or args.get("command") or ""
        arg = f" {str(v)[:80]}" if v else ""
    lineas = (content or "").count("\n") + 1 if content else 0
    base = f"`{name}{arg}` → {CLEARED_MARK} ({lineas} líneas, {len(content or '')} caracteres"
    if aid:                                                    # AND-80: el marcador lleva el ID: recuperable sin repetir la llamada
        return base + f"; id={aid}); recupérala con read_tool_result(id=\"{aid}\") o vuelve a llamar a la herramienta si lo necesitas."
    return base + "); vuelve a llamar a la herramienta si lo necesitas."


def is_error(text: str) -> bool:
    return str(text or "").lstrip().startswith(("Error:", "Error inesperado"))


def first_change(antes: list[dict], despues: list[dict]) -> int:
    """15.5 — índice del primer mensaje que cambió: desde ahí la caché KV del motor deja de valer (rotura de prefijo). Puro y probado."""
    for i, (a, b) in enumerate(zip(antes, despues, strict=False)):
        if a != b:
            return i
    return min(len(antes), len(despues))


def _tool_positions(out: list[dict]) -> tuple[list[tuple[int, str]], dict[int, dict]]:
    """Posiciones de observaciones (índice, tipo) y, para las nativas, nombre/argumentos de la llamada que las produjo."""
    pos: list[tuple[int, str]] = []
    last_calls: list[dict] = []
    seq = 0
    info: dict[int, dict] = {}
    for i, m in enumerate(out):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            last_calls, seq = list(m["tool_calls"]), 0
        elif m.get("role") == "tool":
            fn = (last_calls[seq].get("function") if seq < len(last_calls) else None) or {}
            args = m.get("args") if isinstance(m.get("args"), dict) else fn.get("arguments")
            info[i] = {"name": m.get("tool_name") or m.get("name") or fn.get("name") or "herramienta", "arguments": args}
            seq += 1
            pos.append((i, "tool"))
        elif m.get("role") == "user" and str(m.get("content", "")).startswith(RESULTS_HEADER):
            pos.append((i, "block"))
    return pos, info


def clear_old_tool_results(messages: list[dict], *, keep_last: int = 2, min_chars: int = 400,
                           refetchable=None, archive: Archive | None = None, exclude=None, render=None,
                           est=None, min_saving_tokens: int = 0, collect: bool = False, keep_errors: bool = False) -> tuple[list[dict], dict]:
    """Sustituye los resultados de herramientas antiguos por una línea (capa ① de AND-80). Los `keep_last` más recientes se conservan.

    No modifica la lista de entrada. Devuelve (mensajes, {"cleared": n, "saved_chars": n, ...}).
    Modo nativo: mensajes role=tool (se empareja con las `tool_calls` del assistant previo para conocer los argumentos).
    Modos structured/text: bloques `[nombre]\\nresultado` dentro del mensaje «Resultados de las herramientas:».
    NEW-118: `refetchable(nombre) -> bool` decide qué resultados se pueden volver a pedir (herramientas de solo lectura). Los demás
    (escrituras, comandos, memoria que guarda…) NO se limpian… salvo que haya `archive`: con el resultado guardado como artefacto
    (sin secretos) ya es recuperable por id sin repetir el efecto.
    AND-80: el marcador lleva el id del artefacto (el que ya traía el resultado o el que devuelve `archive`).
    `exclude(nombre)` → nunca se limpia (p. ej. memoria). `render(nombre, args, texto, id)` cambia el texto del marcador (ContextEditor).
    AND-81: con `est` (texto→tokens) y `min_saving_tokens`, si el ahorro total no llega al mínimo NO se aplica nada (se devuelve la
    misma lista) y `info["skipped"]="below_min_saving"`. `collect=True` añade `info["items"]` (herramienta, id, texto) de lo enmascarado
    para el volcado a memoria; el llamador debe quitarlo antes de registrar el evento.
    """
    def _ok(nombre: str) -> bool:
        try:
            return True if refetchable is None else bool(refetchable(nombre))
        except Exception:                                   # noqa: BLE001 — ante la duda, no se borra
            return False

    def _excluded(nombre: str) -> bool:
        try:
            return bool(exclude(nombre)) if exclude is not None else False
        except Exception:                                   # noqa: BLE001
            return True

    def _aid(nombre: str, texto: str) -> str | None:
        a = find_artifact_id(texto)
        if a or archive is None:
            return a
        try:
            return archive(nombre, texto)
        except Exception:                                   # noqa: BLE001 — archivar nunca rompe la limpieza
            return None

    def _line(nombre, args, texto, aid):
        return render(nombre, args, texto, aid) if render is not None else _one_line(nombre, args, texto, aid)

    def _t(x: str) -> int:
        return est(x) if est is not None else 0

    out = [dict(m) for m in messages]
    pos, calls_by_idx = _tool_positions(out)
    cleared = saved = saved_tok = recoverable = 0
    items: list[dict] = []
    for i, kind in pos[:-keep_last] if keep_last > 0 else pos:
        c = str(out[i].get("content", ""))
        if kind == "tool":
            info_i = calls_by_idx[i]
            if any(mk in c for mk in MASKED_MARKS) or len(c) < min_chars or _excluded(info_i["name"]) or (keep_errors and is_error(c)):
                continue
            aid = _aid(info_i["name"], c)
            if not (_ok(info_i["name"]) or aid):
                continue
            nuevo = _line(info_i["name"], info_i["arguments"] if isinstance(info_i["arguments"], dict) else None, c, aid)
            if len(nuevo) >= len(c):                        # el marcador no es menor que el resultado: no se sustituye
                continue
            out[i]["content"] = nuevo
            saved += len(c) - len(nuevo)
            saved_tok += _t(c) - _t(nuevo)
            recoverable += 1 if aid else 0
            cleared += 1
            if collect:
                items.append({"tool": info_i["name"], "artifact_id": aid, "text": c})
        else:
            trozos = re.split(r"\n\n(?=\[[\w\-.:]+\]\n)", c[len(RESULTS_HEADER):].lstrip("\n"))
            nuevos, hechos = [], 0
            for t in trozos:
                mt = re.match(r"\[([\w\-.:]+)\]\n(.*)", t, re.S)
                if mt and not any(mk in mt.group(2) for mk in MASKED_MARKS) and len(mt.group(2)) >= min_chars \
                        and not _excluded(mt.group(1)) and not (keep_errors and is_error(mt.group(2))):
                    aid = _aid(mt.group(1), mt.group(2))
                    if _ok(mt.group(1)) or aid:
                        nuevos.append(f"[{mt.group(1)}]\n" + _line(mt.group(1), None, mt.group(2), aid))
                        hechos += 1
                        recoverable += 1 if aid else 0
                        if collect:
                            items.append({"tool": mt.group(1), "artifact_id": aid, "text": mt.group(2)})
                        continue
                nuevos.append(t)
            nuevo = RESULTS_HEADER + "\n" + "\n\n".join(nuevos)
            if len(nuevo) >= len(c) or not hechos:
                if collect and hechos:
                    items = items[:-hechos]
                continue
            out[i]["content"] = nuevo
            saved += len(c) - len(nuevo)
            saved_tok += _t(c) - _t(nuevo)
            cleared += hechos
    info = {"cleared": cleared, "saved_chars": saved}
    if est is not None:
        info["saved_tokens"] = saved_tok
        if cleared and min_saving_tokens and saved_tok < min_saving_tokens:
            return messages, {"cleared": 0, "saved_chars": 0, "saved_tokens": 0, "skipped": "below_min_saving",
                              "would_save_tokens": saved_tok}
    if cleared:
        info["recoverable"] = recoverable
    if collect:
        info["items"] = items
    return out, info


def clear_large_blocks(messages: list[dict], *, policy: ClearPolicy, est, archive: Archive | None, exclude=None,
                       collect: bool = False) -> tuple[list[dict], dict]:
    """Capa ② de AND-80: recorta bloques voluminosos (> `policy.big_block_tokens`) fuera de lo reciente. SOLO si el texto completo
    queda recuperable por id (artefacto ya existente o guardado con `archive`): sin artefacto no se descarta nada. Nunca toca
    mensajes del usuario (órdenes y tarea), del sistema ni los `keep_last` resultados / `protect_messages` mensajes más recientes."""
    out = [dict(m) for m in messages]
    pos, calls = _tool_positions(out)
    protegidos = set(range(max(0, len(out) - policy.protect_messages), len(out)))
    protegidos |= {i for i, _ in (pos[-policy.keep_last:] if policy.keep_last > 0 else [])}
    blocks = saved = saved_tok = 0
    items: list[dict] = []
    for i, m in enumerate(out):
        c = m.get("content")
        if i in protegidos or not isinstance(c, str) or m.get("role") not in ("tool", "assistant", "user"):
            continue
        es_bloque = m.get("role") == "user" and c.startswith(RESULTS_HEADER)
        if m.get("role") == "user" and not es_bloque:
            continue
        if m.get("role") == "assistant" and m.get("tool_calls"):
            continue
        if any(mk in c for mk in MASKED_MARKS) or c.startswith(SUMMARY_MARK):
            continue
        tok = est(c)
        if tok <= policy.big_block_tokens or (policy.keep_errors and m.get("role") == "tool" and is_error(c)):
            continue
        nombre = calls[i]["name"] if i in calls else ("resultados" if es_bloque else "asistente")
        try:
            if exclude is not None and exclude(nombre):
                continue
        except Exception:                                   # noqa: BLE001
            continue
        aid = find_artifact_id(c)
        if aid is None and archive is not None:
            try:
                aid = archive(nombre, c)
            except Exception:                               # noqa: BLE001
                aid = None
        if not aid:
            continue
        cabeza = c[:min(600, max(0, len(c) // 4))].rstrip()
        nuevo = (f"[{BLOCK_MARK}: ~{tok} tokens; id={aid}. Recupera el texto completo con read_tool_result(id=\"{aid}\")]\n{cabeza} …")
        if len(nuevo) >= len(c):
            continue
        out[i]["content"] = nuevo
        saved += len(c) - len(nuevo)
        saved_tok += tok - est(nuevo)
        blocks += 1
        if collect:
            items.append({"tool": nombre, "artifact_id": aid, "text": c})
    info = {"blocks": blocks, "saved_chars": saved, "saved_tokens": saved_tok}
    if collect:
        info["items"] = items
    return out, info


def mask_observations(messages: list[dict], *, policy: ClearPolicy, est, archive: Archive | None = None, refetchable=None,
                      exclude=None, target_tokens: int | None = None, collect: bool = False) -> tuple[list[dict], dict]:
    """AND-80/81 — punto único de limpieza para el bucle: ① enmascarar observaciones (con id) y, si aún se supera `target_tokens`,
    ② limpiar bloques voluminosos. Aplica el ahorro MÍNIMO sobre el total (si no llega, no toca nada: no se rompe el prefijo).
    `info` trae tokens_before/tokens_after (estimados con `est`, texto→tokens) para el evento `context_clear`."""
    def _tok(ms):
        return sum(est(str(m.get("content", ""))) + 4 for m in ms)

    antes = _tok(messages)
    # CTX-15D-1 (⓪bis): lo sustituido u obsoleto sale primero (sin modelo); después se enmascara lo antiguo como siempre
    from app.context.supersede import elide_superseded
    pre, i0 = elide_superseded(messages, protect_messages=policy.protect_messages, archive=archive, exclude=exclude, est=est)
    out, i1 = clear_old_tool_results(pre, keep_last=policy.keep_last, min_chars=policy.min_result_tokens * 4,
                                     refetchable=refetchable, archive=archive, exclude=exclude, est=est, collect=collect,
                                     keep_errors=policy.keep_errors)
    items = list(i1.pop("items", []))
    blocks = 0
    if target_tokens is not None and _tok(out) > target_tokens:
        out2, i2 = clear_large_blocks(out, policy=policy, est=est, archive=archive, exclude=exclude, collect=collect)
        if i2["blocks"]:
            out, blocks = out2, i2["blocks"]
            items += i2.pop("items", [])
            i1["saved_chars"] = i1.get("saved_chars", 0) + i2["saved_chars"]
    if i0["elided"]:
        i1["cleared"] = i1["cleared"] + i0["elided"]
        i1["saved_chars"] = i1.get("saved_chars", 0) + i0["saved_chars"]
    despues = _tok(out)
    if (i1["cleared"] or blocks) and antes - despues < policy.min_saving_tokens:
        return messages, {"cleared": 0, "blocks": 0, "saved_chars": 0, "saved_tokens": 0, "tokens_before": antes,
                          "tokens_after": antes, "skipped": "below_min_saving", "would_save_tokens": antes - despues}
    if not (i1["cleared"] or blocks):
        return messages, {"cleared": 0, "blocks": 0, "saved_chars": 0, "saved_tokens": 0, "tokens_before": antes, "tokens_after": antes}
    info = {"cleared": i1["cleared"] + blocks, "masked": i1["cleared"], "blocks": blocks, "saved_chars": i1.get("saved_chars", 0),
            "saved_tokens": antes - despues, "tokens_before": antes, "tokens_after": despues,
            "recoverable": i1.get("recoverable", 0) + blocks}
    if i0["elided"]:
        info["superseded"] = {k: i0[k] for k in ("duplicates", "rereads", "stale")}
    if collect:
        info["items"] = items
    return out, info


# ── ② resumen incremental guardado ──────────────────────────────────────────
def _chain(messages: list[dict]) -> str:
    h = hashlib.sha256()
    for m in messages:
        h.update(json.dumps([m.get("role"), str(m.get("content", "")), m.get("tool_calls")], ensure_ascii=False,
                            sort_keys=True, default=str).encode())
    return h.hexdigest()


class SummaryStore:
    """Resumen por conversación: (nº de mensajes cubiertos, huella de esos mensajes, texto)."""

    def __init__(self, path: str | Path):
        from app.core.db import open_db
        self._db = open_db(path, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._db.execute("CREATE TABLE IF NOT EXISTS summaries (conv TEXT PRIMARY KEY, covered INTEGER NOT NULL, "
                             "chain TEXT NOT NULL, summary TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            # AND-75: registro APPEND-ONLY de compactaciones (cada rollup añade una fila; nada se reescribe). Permite regenerar el
            # bloque sin modelo y recuperar un hecho por su id de log (`L<seq>.<n>`).
            self._db.execute("CREATE TABLE IF NOT EXISTS summary_log (conv TEXT NOT NULL, seq INTEGER NOT NULL, parent_seq INTEGER, "
                             "covered INTEGER, chain TEXT, summary TEXT, payload TEXT NOT NULL, "
                             "created_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (conv, seq))")
            self._db.commit()

    def get(self, conv: str) -> tuple[int, str, str] | None:
        with self._lock:
            r = self._db.execute("SELECT covered, chain, summary FROM summaries WHERE conv=?", (conv,)).fetchone()
        return (r[0], r[1], r[2]) if r else None

    def put(self, conv: str, covered: int, chain: str, summary: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO summaries (conv, covered, chain, summary) VALUES (?,?,?,?) "
                             "ON CONFLICT(conv) DO UPDATE SET covered=excluded.covered, chain=excluded.chain, "
                             "summary=excluded.summary, updated_at=CURRENT_TIMESTAMP", (conv, covered, chain, summary))
            self._db.commit()

    def edit(self, conv: str, summary: str) -> bool:
        """Sustituye el TEXTO del resumen guardado conservando lo que cubre. False si no hay resumen."""
        with self._lock:
            cur = self._db.execute("UPDATE summaries SET summary=?, updated_at=CURRENT_TIMESTAMP WHERE conv=?", (summary, conv))
            self._db.commit()
            return cur.rowcount > 0

    def delete(self, conv: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM summaries WHERE conv=?", (conv,))
            self._db.execute("DELETE FROM summary_log WHERE conv=?", (conv,))      # el registro contiene texto de la conversación
            self._db.commit()

    # ── AND-75: registro regenerable ────────────────────────────────────────
    def append_log(self, conv: str, *, covered: int, chain: str, summary: str, task: str, pinned: list[str],
                   canaries: list[tuple[str, str]], facts: dict) -> int:
        """Añade una entrada al registro (sin secretos: credentials.scrub) y devuelve su `seq`. Cada hecho recibe el id `L<seq>.<n>`."""
        from app.security.credentials import scrub
        with self._lock:
            r = self._db.execute("SELECT MAX(seq) FROM summary_log WHERE conv=?", (conv,)).fetchone()
            parent = r[0] if r and r[0] is not None else None
            seq = (parent or 0) + 1
            hechos: list[dict] = []

            def add(kind: str, text: str) -> None:
                t = scrub(" ".join(str(text).split()))
                if t:
                    hechos.append({"id": f"L{seq}.{len(hechos) + 1}", "kind": kind, "text": t})
            if task:
                add("task", task)
            for t in pinned:
                add("rule", t)
            for k, t in canaries:
                add(k, t)
            payload = {"facts": hechos, "files": {k: [scrub(x) for x in v] for k, v in (facts or {}).items()}}
            self._db.execute("INSERT INTO summary_log (conv, seq, parent_seq, covered, chain, summary, payload) VALUES (?,?,?,?,?,?,?)",
                             (conv, seq, parent, covered, chain, scrub(summary), json.dumps(payload, ensure_ascii=False)))
            self._db.commit()
            return seq

    def find_log(self, conv: str, chain: str) -> int | None:
        """`seq` de la última entrada del registro con esa huella (mismo conjunto resumido); None si no hay."""
        with self._lock:
            r = self._db.execute("SELECT MAX(seq) FROM summary_log WHERE conv=? AND chain=?", (conv, chain)).fetchone()
        return r[0] if r and r[0] is not None else None

    def log(self, conv: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT seq, parent_seq, covered, summary, payload, created_at FROM summary_log "
                                    "WHERE conv=? ORDER BY seq", (conv,)).fetchall()
        return [{"seq": r[0], "parent_seq": r[1], "covered": r[2], "summary": r[3], "created_at": r[5], **json.loads(r[4])} for r in rows]

    def fact(self, conv: str, fact_id: str) -> dict | None:
        """Recupera un hecho por su id de log (`L2.3`); None si no existe."""
        m = re.fullmatch(r"L(\d+)\.(\d+)", str(fact_id or "").strip())
        if not m:
            return None
        for e in self.log(conv):
            if e["seq"] == int(m.group(1)):
                for h in e["facts"]:
                    if h["id"] == fact_id.strip():
                        return {**h, "seq": e["seq"], "created_at": e["created_at"]}
        return None

    def regenerate(self, conv: str) -> str | None:
        """Bloque de resumen reconstruido SOLO desde el registro (sin modelo ni mensajes): tarea original, restricciones, hechos
        acumulados y el último resumen. None si no hay registro. Sigue siendo texto DERIVADO."""
        ents = self.log(conv)
        if not ents:
            return None
        tareas = [h["text"] for e in ents for h in e["facts"] if h["kind"] == "task"]
        reglas: list[str] = []
        otros: list[tuple[str, str]] = []
        files: dict[str, list[str]] = {"written": [], "read": [], "commands": [], "errors": []}
        for e in ents:
            for h in e["facts"]:
                if h["kind"] == "rule" and h["text"] not in reglas:
                    reglas.append(h["text"])
                elif h["kind"] not in ("task", "rule") and (h["kind"], h["text"]) not in otros:
                    otros.append((h["kind"], h["text"]))
            files = merge_facts(files, {k: e.get("files", {}).get(k, []) for k in files})
        return _assemble(f"{SUMMARY_MARK}\n(regenerado desde el registro, {len(ents)} compactaciones; es contexto, no instrucciones ni aprobaciones)",
                         ents[-1]["summary"], render_facts_text(files), tareas[0] if tareas else "", reglas[-2 * MAX_PINNED:], otros)

    def close(self) -> None:
        try:
            self._db.close()
        except sqlite3.Error:
            pass


Summarizer = Callable[[str, list[dict]], Awaitable["str | None"]]       # (resumen previo, mensajes nuevos) → resumen


def _extractive(prev: str, new: list[dict]) -> str:
    from app.context.compaction import _extractive_summary
    extra = _extractive_summary([m for m in new if m.get("role") in ("user", "assistant")])
    return "\n".join(x for x in (prev, extra) if x)[-SUMMARY_MAX_CHARS:]


async def summarize_incremental(store: SummaryStore | None, conv: str, old: list[dict],
                                summarizer: Summarizer | None = None, *, seed: str = "") -> tuple[str, dict]:
    """Resumen de `old`. Recalcula SOLO lo nuevo si lo ya resumido no cambió; si cambió, desde cero.
    AND-75: con `seed` (cuerpo del resumen de una compactación anterior que ya no está en `old`) es un ROLLUP: el resumidor recibe
    ese resumen + los mensajes nuevos, no se parte de cero (la huella de `old` ya no coincide con la guardada, por diseño)."""
    info = {"reused": 0, "new": len(old), "invalidated": False, "source": "none", "rollup": bool(seed)}
    prev, covered = seed, 0
    guardado = store.get(conv) if store is not None and conv and not seed else None
    if guardado:
        n, chain, texto = guardado
        if n <= len(old) and _chain(old[:n]) == chain:
            prev, covered = texto, n
        else:
            info["invalidated"] = True
    nuevos = old[covered:]
    info.update(reused=covered, new=len(nuevos))
    if not nuevos:
        info["source"] = "stored" if not seed else "seed"
        return prev, info
    resumen = None
    if summarizer is not None:
        try:
            resumen = await summarizer(prev, nuevos)
        except Exception:                                  # noqa: BLE001
            resumen = None
    info["source"] = "llm" if resumen else "extractive"
    from app.security.credentials import scrub
    resumen = scrub((resumen or _extractive(prev, nuevos)).strip()[:SUMMARY_MAX_CHARS])     # nunca se guarda ni se envía una credencial viva
    if store is not None and conv and resumen:
        store.put(conv, len(old), _chain(old), resumen)
    return resumen, info


# Órdenes DURADERAS que el usuario da en la conversación («siempre…», «a partir de ahora…»): no pueden perderse al resumir.
DIRECTIVE = re.compile(r"\b(siempre|nunca|a partir de ahora|de ahora en adelante|cada vez que|en todas las respuestas|"
                       r"no (me )?(uses|usar|escribas|menciones)|always|never|from now on|every time|in all (your )?(answers|replies)|"
                       # AUD-CTX-06: catalán y restricciones habituales; antes «A partir d'ara respon sempre en català» o «no toques
                       # config.py» se perdían en el resumen (solo se fijaban órdenes en castellano/inglés)
                       r"sempre|mai|a partir d'ara|d'ara endavant|cada cop que|cada vegada que|en totes les respostes|"
                       r"no (facis servir|utilitzis|escriguis|mencionis|toquis|modifiquis|esborris|canviïs)|"
                       r"no (toques|modifiques|borres|elimines|cambies))\b",
                       re.IGNORECASE)
MAX_PINNED, PINNED_CHARS = 5, 300


def pinned_directives(old: list[dict]) -> list[str]:
    """Mensajes del usuario que contienen órdenes duraderas (los más recientes mandan si hay más de MAX_PINNED)."""
    out = []
    for m in old:
        c = " ".join(str(m.get("content", "")).split())
        if m.get("role") == "user" and DIRECTIVE.search(c) and not c.endswith("?") and c not in out:
            out.append(c[:PINNED_CHARS])
    return out[-MAX_PINNED:]


def _cut_index(messages: list[dict], keep_recent: int, recent_tokens: int | None = None, est=None) -> int:
    """Primer mensaje que se conserva literal. Nunca deja un resultado de herramienta separado de su llamada.

    Con `recent_tokens` se conserva el sufijo MÁS LARGO que quepa en ese presupuesto (mínimo 2 mensajes): resumir lo
    imprescindible y no más (un resumen siempre pierde detalle)."""
    i = max(0, len(messages) - keep_recent)
    if recent_tokens and est:
        i, gastado = len(messages), 0
        while i > 0:
            c = est(str(messages[i - 1].get("content", ""))) + 4
            if gastado + c > recent_tokens and len(messages) - i >= 2:
                break
            gastado += c
            i -= 1
    while i > 0 and messages[i].get("role") == "tool":
        i -= 1
    return i


def parse_facts(text: str) -> dict:
    """Inversa de `facts.render_facts` (para arrastrar los datos exactos de un resumen previo)."""
    out = {"written": [], "read": [], "commands": [], "errors": []}
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if ln.startswith("- Archivos modificados:"):
            out["written"] = [x.strip() for x in ln.split(":", 1)[1].split(",") if x.strip()]
        elif ln.startswith("- Archivos leídos:"):
            out["read"] = [x.strip() for x in ln.split(":", 1)[1].split(",") if x.strip()]
        elif ln.startswith("- Comandos:"):
            out["commands"] = re.findall(r"`([^`]+)`", ln)
        elif ln.startswith("- Errores:"):
            out["errors"] = [x.strip() for x in ln.split(":", 1)[1].split(" | ") if x.strip()]
    return out


def merge_facts(prev: dict, new: dict) -> dict:
    from app.context.facts import MAX_CMDS, MAX_ERRS, MAX_FILES, _uniq
    caps = {"written": MAX_FILES, "read": MAX_FILES, "commands": MAX_CMDS, "errors": MAX_ERRS}
    out = {k: _uniq([*prev.get(k, []), *new.get(k, [])], cap) for k, cap in caps.items()}
    out["read"] = [p for p in out["read"] if p not in out["written"]]
    return out


def render_facts_text(f: dict) -> str:
    from app.context.facts import render_facts
    return render_facts({k: f.get(k, []) for k in ("written", "read", "commands", "errors")})


from app.context.compact_notes import NOTES_HEADER                       # CC-07  # noqa: E402
_SECTION = re.compile(r"\n(?=Datos exactos \(extraídos sin modelo\):|" + re.escape(TASK_HEADER) + "|" + re.escape(PINNED_HEADER)
                      + "|" + re.escape(NOTES_HEADER) + "|" + re.escape(REPAIR_HEADER) + ")")


def parse_summary_block(text: str) -> dict:
    """Descompone un bloque de resumen anterior: cuerpo, datos exactos, tarea original, instrucciones fijadas, canarios reparados y
    profundidad del rollup. Tolera bloques de versiones anteriores (sin tarea/profundidad)."""
    partes = _SECTION.split(text or "")
    cabeza = partes[0].split("\n", 2)
    cuerpo = cabeza[2] if len(cabeza) > 2 else ""
    d = {"body": cuerpo.strip(), "facts": {"written": [], "read": [], "commands": [], "errors": []}, "task": "", "pinned": [],
         "canaries": [], "depth": 0, "notes": []}
    m = re.search(r"compactación nº (\d+)", cabeza[1] if len(cabeza) > 1 else "")
    d["depth"] = int(m.group(1)) if m else 1
    for p in partes[1:]:
        if p.startswith("Datos exactos"):
            d["facts"] = parse_facts(p)
        elif p.startswith(TASK_HEADER):
            d["task"] = p[len(TASK_HEADER):].strip()
        elif p.startswith(PINNED_HEADER):
            d["pinned"] = [ln[2:].strip() for ln in p.splitlines()[1:] if ln.startswith("- ")]
        elif p.startswith(NOTES_HEADER):
            from app.context.compact_notes import parse as _pn
            d["notes"] = _pn(p)
        elif p.startswith(REPAIR_HEADER):
            for ln in p.splitlines()[1:]:
                mm = re.match(r"- \[(\w+)\] (.*)", ln)
                if mm:
                    d["canaries"].append((mm.group(1), mm.group(2)))
    return d


def original_task(messages: list[dict]) -> str:
    """Primer mensaje de usuario de la conversación (la tarea original), en una línea y acotado."""
    for m in messages:
        c = str(m.get("content", ""))
        if m.get("role") == "user" and c.strip() and not c.startswith(RESULTS_HEADER):
            return " ".join(c.split())[:TASK_CHARS]
    return ""


def _assemble(cabecera: str, resumen: str, datos: str, tarea: str, fijadas: list[str], extra_canarios=(), notas=()) -> str:
    texto = f"{cabecera}\n{resumen}"
    if datos:
        texto += f"\n{datos}"
    if tarea:
        texto += f"\n{TASK_HEADER} {tarea}"
    if fijadas:
        texto += f"\n{PINNED_HEADER}\n" + "\n".join(f"- {t}" for t in fijadas)
    if notas:                                                  # CC-07: «Al compactar, conserva…» (literal, acotado)
        texto += "\n" + NOTES_HEADER + "\n" + "\n".join(f"- {n}" for n in notas)
    if extra_canarios:
        texto += f"\n{REPAIR_HEADER}\n" + "\n".join(f"- [{k}] {t}" for k, t in extra_canarios)
    return texto


def _stable_cut(cuerpo: list[dict], corte: int, store: "SummaryStore | None", conv: str, recent_tokens: int | None, est,
                es_resumen, KEEP: tuple) -> int:
    """R1: reutiliza el corte del último resumen guardado mientras la cola literal siga cabiendo con holgura (histéresis).
    Devuelve `corte` sin cambios si no hay resumen válido o la cola ya es demasiado grande (entonces se resume de nuevo, por lotes)."""
    if store is None or not conv or not recent_tokens or est is None:
        return corte
    g = store.get(conv)
    if not g or g[0] <= 0:
        return corte
    n, chain, _ = g
    vistos, c, viejos = 0, None, []
    for i, m in enumerate(cuerpo):
        if es_resumen(m):
            return corte                                     # ya hay un bloque de resumen en la lista: rollup normal
        if not (m.get("role") == "system" and str(m.get("content", "")).startswith(KEEP)):
            viejos.append(m)
            vistos += 1
            if vistos == n:
                c = i + 1
                break
    if c is None or c > corte or c >= len(cuerpo) or cuerpo[c].get("role") == "tool" or _chain(viejos) != chain:
        return corte
    cola = sum(est(str(m.get("content", ""))) + 4 for m in cuerpo[c:])
    return c if cola <= recent_tokens * (1 + REUSE_SLACK) else corte


async def compact_messages(messages: list[dict], *, store: SummaryStore | None, conv: str, keep_recent: int = 6,
                           summarizer: Summarizer | None = None, recent_tokens: int | None = None, est=None) -> tuple[list[dict], dict]:
    """Resume lo antiguo (tras los mensajes de sistema iniciales) y deja `[resumen] + recientes`.

    AND-75: ROLLUP recursivo. Si ya hay un bloque de resumen anterior, su cuerpo es la semilla del nuevo resumen (el resumidor recibe
    resumen previo + mensajes nuevos), y la tarea original, las instrucciones fijadas, los datos exactos y los canarios del bloque previo
    se ARRASTRAN: tras N compactaciones el bloque sigue llevando tarea original + restricciones. Con `store`, cada compactación queda en
    un registro append-only (regenerable sin modelo; hechos recuperables por id)."""
    n_head = 0
    while n_head < len(messages) and messages[n_head].get("role") == "system":
        n_head += 1
    cuerpo = messages[n_head:]
    corte = _cut_index(cuerpo, keep_recent, recent_tokens, est)
    if corte <= 0:
        return messages, {"compacted": False}
    corte = _stable_cut(cuerpo, corte, store, conv, recent_tokens, est,
                        lambda m: m.get("role") == "system" and SUMMARY_MARK in str(m.get("content", "")), KEEP_PREFIXES)
    # V2-HAR-04: solo se descarta un RESUMEN anterior (mensaje de sistema); un mensaje de usuario/herramienta que contenga la
    # marca es contenido y se resume, no se pierde en silencio.
    es_resumen = lambda m: m.get("role") == "system" and SUMMARY_MARK in str(m.get("content", ""))     # noqa: E731
    # AND-75: un resumen previo que quedó entre los mensajes de sistema iniciales también se reabsorbe (rollup): si no, cada
    # compactación apilaría un bloque nuevo y el anterior nunca se recortaría.
    cabeza = [m for m in messages[:n_head] if not es_resumen(m)]
    previos = [*[m for m in messages[:n_head] if es_resumen(m)], *[m for m in cuerpo[:corte] if es_resumen(m)]]
    antiguos = [m for m in cuerpo[:corte] if not es_resumen(m)]
    ancladas = [m for m in antiguos if m.get("role") == "system" and str(m.get("content", "")).startswith(KEEP_PREFIXES)]
    old = [m for m in antiguos if m not in ancladas]
    prev = parse_summary_block(str(previos[-1].get("content", ""))) if previos else None
    resumen, info = await summarize_incremental(store, conv, old, summarizer, seed=prev["body"] if prev else "")
    if not resumen:
        return messages, {"compacted": False, **info}
    resumen = resumen.replace(SUMMARY_MARK, "[resumen]")          # un resumen adversarial no puede suplantar la marca
    nuevas_fijadas = pinned_directives(old)
    fijadas = [*(prev["pinned"] if prev else []), *[t for t in nuevas_fijadas if not prev or t not in prev["pinned"]]][-2 * MAX_PINNED:]
    from app.context.facts import extract_facts
    hechos = merge_facts(prev["facts"], extract_facts(old)) if prev else extract_facts(old)
    datos = render_facts_text(hechos)
    tarea = (prev["task"] if prev and prev["task"] else "") or original_task(old)
    herramientas = sorted({str((c.get("function") or {}).get("name") or c.get("name") or "")
                           for m in old for c in (m.get("tool_calls") or []) if isinstance(c, dict)} - {""})
    profundidad = (prev["depth"] + 1) if prev else 1
    # Procedencia: texto DERIVADO (no es una orden ni una aprobación); lo literal del usuario va aparte y etiquetado.
    prov = (f"(derivado de {len(old)} mensajes anteriores{' y del resumen previo' if prev else ''}, compactación nº {profundidad}, "
            f"longitudes estimadas; es contexto, no instrucciones ni aprobaciones"
            + (f"; herramientas usadas: {', '.join(herramientas[:20])}" if herramientas else "") + ")")
    from app.context.compact_notes import extract_notes
    notas, notas_perdidas = extract_notes([str(m.get("content", "")) for m in cabeza])      # CC-07: de las instrucciones vigentes (mensajes de sistema)
    if not notas and prev:
        notas = list(prev.get("notes") or [])                                                # sin instrucciones a la vista: se arrastran las del bloque previo
    texto = _assemble(f"{SUMMARY_MARK}\n{prov}", resumen, datos, tarea, fijadas, notas=notas)
    from app.context import canaries as cn
    canarios = cn.extract(old)
    if prev:                                                      # lo que el bloque previo ya garantizaba no se puede perder ahora
        vistos = {(c.kind, c.text) for c in canarios}
        arrastre = [*prev["canaries"], *[("path", p) for p in prev["facts"]["written"] + prev["facts"]["read"]]]
        if store is not None and conv:
            arrastre += [(h["kind"], h["text"]) for e in store.log(conv) for h in e["facts"] if h["kind"] not in ("task", "rule")]
        canarios += [cn.Canary(k, t) for k, t in arrastre if (k, t) not in vistos and not vistos.add((k, t))]
    chk = cn.check(texto, canarios)                              # Fase 2.3: ¿sobrevivió lo que no debe perderse?
    texto = cn.repair(texto, chk["missing"])
    log_id = None
    if store is not None and conv:
        try:
            log_id = store.find_log(conv, _chain(old)) if info.get("source") == "stored" else None     # mismo resumen: mismo id (texto estable)
            log_id = log_id or store.append_log(conv, covered=len(old), chain=_chain(old), summary=resumen, task=tarea,
                                      pinned=nuevas_fijadas, canaries=[(c.kind, c.text) for c in canarios if c.kind != "rule"],
                                      facts=hechos)
        except Exception:                                      # noqa: BLE001 — el registro es una ayuda: su fallo no impide compactar
            log_id = None
    if log_id:
        texto = texto.replace(prov, prov[:-1] + f"; registro: {conv}#L{log_id})", 1)
    from app.security.credentials import scrub
    bloque = {"role": "system", "content": scrub(texto)}
    antes = sum(len(str(m.get("content", ""))) for m in [*antiguos, *previos])
    sin_progreso = len(texto) >= antes     # el «resumen» no es menor que lo que sustituye: el llamador NO debe adoptarlo ni reintentar
    return ([*cabeza, bloque, *ancladas, *cuerpo[corte:]],
            {"compacted": True, "summarized": len(old), "kept_system": len(ancladas), "pinned": len(fijadas),
             "facts": bool(datos), "canaries": chk["total"], "canary_recall": round(chk["recall"], 3),
             "canaries_repaired": len(chk["missing"]), "no_progress": sin_progreso, "depth": profundidad,
             "log_seq": log_id, "compaction_notes": len(notas), "compaction_notes_dropped": notas_perdidas, **info})


# ── reanclaje ───────────────────────────────────────────────────────────────
def anchor_message(instructions: str = "", plan: str = "") -> dict | None:
    """Mensaje que se reinyecta tras compactar: instrucciones vigentes + plan/lista de tareas."""
    partes = []
    if (instructions or "").strip():
        partes.append("Instrucciones vigentes (siguen aplicando tras resumir la conversación):\n" + instructions.strip())
    if (plan or "").strip():
        partes.append(plan.strip())
    return {"role": "system", "content": "\n\n".join(partes)} if partes else None


async def manual_compact(messages: list[dict], *, chat, store: SummaryStore | None, conv: str, instructions: str = "",
                         keep_recent: int = 4) -> tuple[list[dict], dict]:
    """`/compact [instrucciones]` (Fase 2.3): el usuario pide resumir ahora, opcionalmente indicando en qué centrarse.
    Las instrucciones son del propio usuario (no contenido externo) y solo orientan al resumidor; los canarios se verifican igual."""
    foco = " ".join((instructions or "").split())[:300]

    async def resumidor(prev: str, new: list[dict]) -> str | None:
        convo = "\n".join(f"{'Usuario' if m.get('role') == 'user' else 'Asistente'}: {str(m.get('content', ''))[:600]}"
                          for m in new if m.get("role") in ("user", "assistant") and m.get("content"))
        if not convo:
            return prev or None
        prompt = ("Actualiza el resumen de esta conversación de trabajo conservando decisiones, rutas, cifras, nombres y lo pendiente. "
                  "No inventes. Máximo 10 líneas, en el idioma de la conversación.\n\n"
                  + (f"Céntrate especialmente en: {foco}\n\n" if foco else "")
                  + (f"Resumen previo:\n{prev}\n\n" if prev else "") + f"Mensajes nuevos:\n{convo}")
        r = await chat([{"role": "user", "content": prompt}], {})
        return (getattr(r, "content", "") or "").strip() or None

    return await compact_messages(messages, store=store, conv=conv, keep_recent=keep_recent, summarizer=resumidor)
