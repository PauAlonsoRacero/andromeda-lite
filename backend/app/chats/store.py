"""store.py — conversaciones en SQLite con FTS5 (F53, §4.16-1).

Sustituye al JSON único `andromeda_conversations` de ui_state.json:
  · transacciones y WAL (una escritura interrumpida ya no corrompe todos los chats);
  · búsqueda de texto con FTS5 (`search`), sin releer megas por consulta;
  · API incremental (añadir mensaje, renombrar, borrar) además del guardado completo
    que sigue usando el frontend actual (`replace_all`, modo de compatibilidad).

Fidelidad: `list_conversations()` devuelve los mismos objetos que se guardaron
(las claves que no tienen columna propia viajan en `extra`/`body`).
Incógnito: una conversación con `incognito: true` NO se guarda nunca.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from app.core.db import open_db
from app.data.migration_runner import Migration

CONV_KEY = "andromeda_conversations"          # clave histórica en ui_state.json
_CONV_COLS = {"id": "id", "title": "title", "createdAt": "created_at", "updatedAt": "updated_at",
              "projectId": "project_id", "favorite": "favorite"}
_MSG_COLS = {"id": "msg_id", "role": "role", "timestamp": "timestamp"}


TITLE_SHOWN = 120          # = MAX_TITLE de services/titleEdit.js


def _full_title(title: str | None, first: str | None) -> str | None:
    """Los títulos automáticos se guardaban cortados a 42 letras con «…»: se devuelve entero si es el principio del primer mensaje."""
    if not title or not first or len(title) > 43 or not title.endswith("…") or not first.startswith(title[:-1]):
        return title
    s = " ".join(first.split())
    if len(s) <= TITLE_SHOWN:
        return s
    cut = s[:TITLE_SHOWN - 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > TITLE_SHOWN * .6 else cut) + "…"


# ── Esquema (migración 1) ───────────────────────────────────────────────────
def _m1_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE conversations(
        id TEXT PRIMARY KEY, title TEXT, created_at TEXT, updated_at TEXT,
        project_id TEXT, favorite INTEGER, position INTEGER NOT NULL DEFAULT 0,
        extra TEXT NOT NULL DEFAULT '{}')""")
    conn.execute("""CREATE TABLE messages(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        idx INTEGER NOT NULL, msg_id TEXT, role TEXT, content TEXT NOT NULL DEFAULT '',
        timestamp TEXT, model TEXT, h TEXT NOT NULL, body TEXT NOT NULL DEFAULT '{}')""")
    conn.execute("CREATE INDEX messages_conv ON messages(conversation_id, idx)")
    conn.execute("""CREATE TABLE attachments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_seq INTEGER NOT NULL REFERENCES messages(seq) ON DELETE CASCADE,
        idx INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)""")
    conn.execute("CREATE INDEX attachments_msg ON attachments(message_seq, kind, idx)")
    try:
        conn.execute("""CREATE VIRTUAL TABLE messages_fts USING fts5(
            content, content='messages', content_rowid='seq',
            tokenize='unicode61 remove_diacritics 2')""")
        conn.execute("""CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, content) VALUES (new.seq, new.content); END""")
        conn.execute("""CREATE TRIGGER messages_ad AFTER DELETE ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.seq, old.content); END""")
        conn.execute("""CREATE TRIGGER messages_au AFTER UPDATE OF content ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.seq, old.content);
            INSERT INTO messages_fts(rowid, content) VALUES (new.seq, new.content); END""")
    except sqlite3.OperationalError:
        pass            # SQLite sin FTS5: la búsqueda cae a LIKE (ver search)


def _m2_derived(conn: sqlite3.Connection) -> None:
    """PMN-010: metadatos DERIVADOS de un chat (título/temas/resumen sugeridos). Tabla aparte: nunca toca `conversations`;
    se borra en cascada con el chat. Aditiva: quitar la tabla restaura el estado anterior."""
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_derived(
        conv_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        title TEXT, topics TEXT NOT NULL DEFAULT '[]', summary TEXT, source_rev TEXT,
        manual_title INTEGER NOT NULL DEFAULT 0, prev_title TEXT, title_applied INTEGER NOT NULL DEFAULT 0,
        rejected TEXT NOT NULL DEFAULT '[]', updated TEXT)""")


CHAT_MIGRATIONS = [Migration(1, "esquema de chats", _m1_schema), Migration(2, "metadatos derivados de chat", _m2_derived)]

MIN_SIGNAL_TERMS = 4            # PMN-010: por debajo de esto no hay señal y se rechaza sugerir título/temas (abstención)
MAX_TITLE = 60
MAX_TOPICS = 3


def source_revision(conv: dict) -> str:
    """Revisión de la fuente: huella de los mensajes de usuario/asistente. Si cambia, lo derivado queda `stale`."""
    h = hashlib.sha1(usedforsecurity=False)
    for m in conv.get("messages") or ():
        if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
            h.update(f"{m.get('role')}\x1f{m.get('content') if isinstance(m.get('content'), str) else ''}\x1e".encode("utf-8", "replace"))
    return h.hexdigest()[:16]


def derive_meta(conv: dict, suggest=None) -> dict:
    """Título breve, temas y resumen de un chat SIN modelo (determinista); `suggest(conv)->dict` permite uno. Se abstiene
    ({abstained: True}) si no hay señal suficiente. No lee nada fuera del chat y no decide dónde vive el chat."""
    from app.chats.topic_map import _terms
    msgs = [m for m in conv.get("messages") or () if isinstance(m, dict) and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str) and m["content"].strip()]
    usuario = [m["content"].strip() for m in msgs if m["role"] == "user"]
    texto = "\n".join(usuario)
    terminos, superficie = _terms(texto)
    if not usuario or len(terminos) < MIN_SIGNAL_TERMS:
        return {"abstained": True, "reason": "sin señal suficiente"}
    if suggest is not None:
        got = suggest(conv) or {}
        return {"title": str(got.get("title") or "")[:MAX_TITLE], "topics": [str(t)[:40] for t in (got.get("topics") or [])][:MAX_TOPICS],
                "summary": str(got.get("summary") or "")[:200], "abstained": False}
    primera = re.split(r"(?<=[.!?¿?])\s+|\n", usuario[0])[0].strip(" ¿?¡!.")
    titulo = primera if len(primera) <= MAX_TITLE else primera[:MAX_TITLE - 1].rsplit(" ", 1)[0] + "…"
    ordenados = sorted(terminos.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_TOPICS]
    return {"title": titulo, "topics": [superficie.get(t, t) for t, _ in ordenados],
            "summary": usuario[0][:140] + (f" (+{len(usuario) - 1} mensajes)" if len(usuario) > 1 else ""), "abstained": False}


def _sin_acentos(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", t or "") if unicodedata.category(ch) != "Mn")


def _canon(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fingerprint(conv: dict) -> int:
    """R4: huella barata (hash de cadenas de CPython, sin JSON canónico ni SHA-1) de TODO el contenido de la conversación.
    Solo vale dentro del proceso (el hash de `str` se siembra por proceso): sirve para saltar conversaciones que no cambiaron
    entre dos guardados completos sin releer ni rehashear sus mensajes en SQLite."""
    partes: list = [repr({k: v for k, v in conv.items() if k != "messages"})]
    for m in conv.get("messages") or ():
        if not isinstance(m, dict):
            continue
        att = m.get("attachments")
        if isinstance(att, dict):
            imgs = att.get("images")
            a = (hash(tuple(imgs)) if isinstance(imgs, list) and all(isinstance(x, str) for x in imgs) else repr(imgs),
                 repr({k: v for k, v in att.items() if k != "images"}))
        else:
            a = repr(att)
        c = m.get("content")
        partes.append((hash(c) if isinstance(c, str) else repr(c), a,
                       repr({k: v for k, v in m.items() if k not in ("content", "attachments")})))
    return hash(tuple(partes))


class ChatStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._sink: dict | None = None                 # (con self._lock tomado) huellas de la transacción en curso
        self._fp: dict[str, tuple[int, int]] = {}      # R4: id → (huella, posición) de lo ya confirmado en disco

    # ── conexión ────────────────────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        return open_db(self.db_path)

    @property
    def has_fts(self) -> bool:
        c = self._conn()
        try:
            return c.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone() is not None
        finally:
            c.close()

    def count(self) -> int:
        c = self._conn()
        try:
            return c.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        finally:
            c.close()

    # ── escritura ───────────────────────────────────────────────────────────
    def _upsert(self, c: sqlite3.Connection, conv: dict, position: int) -> bool:
        if not isinstance(conv, dict) or conv.get("incognito"):
            return False                                  # incógnito: nada en disco
        cid = conv.get("id")
        if not isinstance(cid, str) or not cid:
            return False
        fp = _fingerprint(conv)
        if self._fp.get(cid) == (fp, position):
            return True                                   # R4: idéntica a lo ya guardado → ni JSON ni SHA-1 ni escrituras
        if self._sink is not None:                        # huellas pendientes: se confirman tras el commit
            self._sink[cid] = (fp, position)
        cols = {col: conv.get(k) for k, col in _CONV_COLS.items() if k != "id"}
        if cols["favorite"] is not None:
            cols["favorite"] = 1 if cols["favorite"] else 0
        extra = {k: v for k, v in conv.items() if k not in _CONV_COLS and k != "messages"}
        c.execute("""INSERT INTO conversations(id, title, created_at, updated_at, project_id, favorite, position, extra)
                     VALUES(?,?,?,?,?,?,?,?)
                     ON CONFLICT(id) DO UPDATE SET title=excluded.title, created_at=excluded.created_at,
                       updated_at=excluded.updated_at, project_id=excluded.project_id,
                       favorite=excluded.favorite, position=excluded.position, extra=excluded.extra""",
                  (cid, cols["title"], cols["created_at"], cols["updated_at"], cols["project_id"],
                   cols["favorite"], position, _canon(extra)))
        self._sync_messages(c, cid, [m for m in (conv.get("messages") or []) if isinstance(m, dict)])
        return True

    def _sync_messages(self, c: sqlite3.Connection, cid: str, msgs: list[dict]) -> None:
        existentes = c.execute("SELECT seq, h FROM messages WHERE conversation_id=? ORDER BY idx", (cid,)).fetchall()
        nuevos_h = [hashlib.sha1(_canon(m).encode("utf-8"), usedforsecurity=False).hexdigest() for m in msgs]
        i = 0
        while i < len(existentes) and i < len(nuevos_h) and existentes[i][1] == nuevos_h[i]:
            i += 1
        for seq, _ in existentes[i:]:
            c.execute("DELETE FROM messages WHERE seq=?", (seq,))      # cascada a attachments y FTS
        for idx in range(i, len(msgs)):
            self._insert_message(c, cid, idx, msgs[idx], nuevos_h[idx])

    def _insert_message(self, c: sqlite3.Connection, cid: str, idx: int, m: dict, h: str | None = None) -> int:
        h = h or hashlib.sha1(_canon(m).encode("utf-8"), usedforsecurity=False).hexdigest()
        att = m.get("attachments")
        body = {k: v for k, v in m.items() if k not in ("content", "attachments", *_MSG_COLS)}
        images, files, att_extra = [], [], None
        if isinstance(att, dict):
            images = [x for x in (att.get("images") or []) if isinstance(x, str)]
            files = att.get("files") or []
            att_extra = {k: v for k, v in att.items() if k not in ("images", "files")} or None
            if len(images) != len(att.get("images") or []) or not isinstance(files, list):
                images, files, att_extra = [], [], None
                body["_att_raw"] = att
        elif att is not None:
            body["_att_raw"] = att
        if att_extra:
            body["_att_extra"] = att_extra
        if isinstance(att, dict) and "_att_raw" not in body:
            body["_att_keys"] = [k for k in ("images", "files") if k in att]
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        modelo = meta.get("model_used") or meta.get("model")
        contenido = m.get("content")
        if not isinstance(contenido, str):
            body["_content_raw"] = contenido
            contenido = "" if contenido is None else str(contenido)
        cur = c.execute("""INSERT INTO messages(conversation_id, idx, msg_id, role, content, timestamp, model, h, body)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        (cid, idx, m.get("id"), m.get("role"), contenido, m.get("timestamp"),
                         modelo if isinstance(modelo, str) else None, h, _canon(body)))
        seq = cur.lastrowid
        for n, img in enumerate(images):
            c.execute("INSERT INTO attachments(message_seq, idx, kind, data) VALUES(?,?,?,?)", (seq, n, "image", img))
        for n, f in enumerate(files if isinstance(files, list) else []):
            c.execute("INSERT INTO attachments(message_seq, idx, kind, data) VALUES(?,?,?,?)", (seq, n, "file", _canon(f)))
        return seq

    def upsert_conversation(self, conv: dict, position: int | None = None) -> bool:
        with self._lock:
            c = self._conn()
            try:
                if position is None:
                    row = c.execute("SELECT position FROM conversations WHERE id=?", (conv.get("id"),)).fetchone()
                    position = row[0] if row else (c.execute("SELECT COALESCE(MIN(position),0)-1 FROM conversations").fetchone()[0])
                c.execute("BEGIN IMMEDIATE")
                sink = self._sink = {}
                ok = self._upsert(c, conv, position)
                c.commit()
                self._fp.update(sink)
                return ok
            except Exception:
                c.rollback()
                self._fp.pop(conv.get("id"), None)
                raise
            finally:
                self._sink = None
                c.close()

    def replace_all(self, convs: list, *, prune: bool = True) -> int:
        """Guardado completo (compatibilidad con el frontend actual). Atómico.

        `prune=True` (valor por defecto, contrato histórico): borra de SQLite lo que NO viene en `convs`.
        `prune=False`: solo inserta/actualiza; nunca borra (el frontend recorta a 100 chats / 12 MB y no debe arrastrar
        consigo los demás; el guardado por conversación es PUT/DELETE /api/chats/{id})."""
        with self._lock:
            c = self._conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                ids, n = [], 0
                sink = self._sink = {}
                for pos, conv in enumerate(convs or []):
                    if self._upsert(c, conv, pos):
                        ids.append(conv["id"])
                        n += 1
                if prune:
                    if ids:
                        marcas = ",".join("?" * len(ids))
                        c.execute(f"DELETE FROM conversations WHERE id NOT IN ({marcas})", ids)  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
                    else:
                        c.execute("DELETE FROM conversations")
                c.commit()
                self._fp.update(sink)
                if prune:
                    self._fp = {k: v for k, v in self._fp.items() if k in set(ids)}
                return n
            except Exception:
                c.rollback()
                self._fp.clear()
                raise
            finally:
                self._sink = None
                c.close()

    def import_each(self, convs: list) -> tuple[int, list]:
        """QA-10: importación tolerante. Cada conversación va en su propia transacción; las que SQLite no puede guardar (un título
        que no es texto, un entero enorme, un sustituto UTF-16 suelto…) se devuelven aparte en vez de tumbar a todas las demás."""
        n, fallidas = 0, []
        for pos, conv in enumerate(convs or []):
            try:
                if self.upsert_conversation(conv, pos):
                    n += 1
            except Exception:                                  # noqa: BLE001 — datos corruptos: se apartan, no se pierden
                fallidas.append(conv)
        return n, fallidas

    def append_message(self, conv_id: str, msg: dict) -> bool:
        with self._lock:
            c = self._conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                if not c.execute("SELECT 1 FROM conversations WHERE id=?", (conv_id,)).fetchone():
                    c.rollback()
                    return False
                idx = c.execute("SELECT COALESCE(MAX(idx),-1)+1 FROM messages WHERE conversation_id=?", (conv_id,)).fetchone()[0]
                self._insert_message(c, conv_id, idx, msg)
                c.commit()
                self._fp.pop(conv_id, None)
                return True
            except Exception:
                c.rollback()
                raise
            finally:
                c.close()

    def update_fields(self, conv_id: str, auto: bool = False, **fields) -> bool:
        """Renombrar, marcar favorita, etc. Solo columnas conocidas."""
        mapa = {"title": "title", "favorite": "favorite", "projectId": "project_id", "updatedAt": "updated_at"}
        sets, vals = [], []
        for k, v in fields.items():
            if k in mapa:
                sets.append(f"{mapa[k]}=?")
                vals.append((1 if v else 0) if k == "favorite" and v is not None else v)
        if not sets:
            return False
        with self._lock:
            c = self._conn()
            try:
                cur = c.execute(f"UPDATE conversations SET {', '.join(sets)} WHERE id=?", [*vals, conv_id])  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
                if "title" in fields and not auto and cur.rowcount > 0:       # PMN-010: renombrar a mano bloquea el auto-título
                    c.execute("""INSERT INTO chat_derived(conv_id, manual_title) VALUES(?,1)
                                 ON CONFLICT(conv_id) DO UPDATE SET manual_title=1, title='', title_applied=0""", (conv_id,))
                c.commit()
                self._fp.pop(conv_id, None)
                return cur.rowcount > 0
            finally:
                c.close()

    # ── PMN-010: metadatos derivados (vistas reversibles; no mueven chats ni cambian ámbito) ────────────────────────────
    def derive(self, conv_id: str, suggest=None) -> dict | None:
        """Calcula y guarda título/temas/resumen derivados con su `source_rev`. Respeta el título manual (no sugiere título) y
        lo rechazado antes. Abstención = no guarda nada. NO modifica `conversations` (ni título, ni proyecto, ni orden)."""
        conv = self.get(conv_id)
        if conv is None:
            return None
        meta = derive_meta(conv, suggest)
        if meta.get("abstained"):
            return meta
        with self._lock:
            c = self._conn()
            try:
                fila = c.execute("SELECT manual_title, rejected FROM chat_derived WHERE conv_id=?", (conv_id,)).fetchone()
                manual, rech = (bool(fila[0]), json.loads(fila[1] or "[]")) if fila else (False, [])
                if manual or meta["title"] in rech:
                    meta["title"] = ""
                meta["topics"] = [t for t in meta["topics"] if t not in rech]
                rev = source_revision(conv)
                c.execute("""INSERT INTO chat_derived(conv_id, title, topics, summary, source_rev, updated) VALUES(?,?,?,?,?,?)
                             ON CONFLICT(conv_id) DO UPDATE SET title=excluded.title, topics=excluded.topics,
                               summary=excluded.summary, source_rev=excluded.source_rev, updated=excluded.updated""",
                          (conv_id, meta["title"], json.dumps(meta["topics"], ensure_ascii=False), meta["summary"], rev,
                           time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
                c.commit()
            finally:
                c.close()
        return {**meta, "source_rev": rev, "stale": False, "manual_title": manual}

    def derived(self, conv_id: str) -> dict | None:
        conv = self.get(conv_id)
        c = self._conn()
        try:
            r = c.execute("SELECT title, topics, summary, source_rev, manual_title, title_applied, rejected FROM chat_derived "
                          "WHERE conv_id=?", (conv_id,)).fetchone()
        finally:
            c.close()
        if r is None or conv is None:
            return None
        return {"title": r[0] or "", "topics": json.loads(r[1] or "[]"), "summary": r[2] or "", "source_rev": r[3],
                "stale": r[3] != source_revision(conv), "manual_title": bool(r[4]), "title_applied": bool(r[5]),
                "rejected": json.loads(r[6] or "[]")}

    def apply_derived_title(self, conv_id: str) -> bool:
        """Pone el título derivado como título visible SOLO si el usuario no lo fijó a mano. Guarda el anterior (deshacer)."""
        d = self.derived(conv_id)
        if not d or not d["title"] or d["manual_title"]:
            return False
        conv = self.get(conv_id) or {}
        with self._lock:
            c = self._conn()
            try:
                prev = conv.get("title") or ""
                c.execute("UPDATE chat_derived SET prev_title=CASE WHEN title_applied=1 THEN prev_title ELSE ? END, title_applied=1 "
                          "WHERE conv_id=?", (prev, conv_id))
                c.commit()
            finally:
                c.close()
        return self.update_fields(conv_id, title=d["title"], auto=True)

    def reject_derived(self, conv_id: str, field: str = "title") -> bool:
        """Deshace y no vuelve a sugerir lo rechazado (política: hasta que se borre el chat). Si el título derivado estaba
        aplicado, restaura el anterior."""
        d = self.derived(conv_id)
        if d is None or field not in ("title", "topics", "summary"):
            return False
        vals = [d["title"]] if field == "title" else d["topics"] if field == "topics" else []
        with self._lock:
            c = self._conn()
            try:
                prev = c.execute("SELECT prev_title FROM chat_derived WHERE conv_id=?", (conv_id,)).fetchone()[0]
                rech = sorted(set(d["rejected"]) | {v for v in vals if v})
                col = {"title": "title=''", "topics": "topics='[]'", "summary": "summary=''"}[field]
                c.execute(f"UPDATE chat_derived SET {col}, rejected=? WHERE conv_id=?", (json.dumps(rech, ensure_ascii=False), conv_id))  # nosec B608 — fragmento constante
                if field == "title" and d["title_applied"]:
                    c.execute("UPDATE chat_derived SET title_applied=0 WHERE conv_id=?", (conv_id,))
                c.commit()
            finally:
                c.close()
        if field == "title" and d["title_applied"]:
            self.update_fields(conv_id, title=prev or "", auto=True)
        return True

    def derived_views(self, project_id: str | None = None) -> list[dict]:
        """Carpetas VIRTUALES por tema, solo de los chats del ámbito pedido (`project_id` o los sin proyecto): un chat de otro
        proyecto no revela su tema. Orden estable: más chats, luego tema; dentro, por fecha y id. No mueve ningún chat."""
        c = self._conn()
        try:
            rows = c.execute("""SELECT d.conv_id, d.topics, c.updated_at FROM chat_derived d JOIN conversations c ON c.id=d.conv_id
                                WHERE COALESCE(c.project_id,'') = ?""", (project_id or "",)).fetchall()
        finally:
            c.close()
        temas: dict[str, list] = {}
        for cid, topics, upd in rows:
            for t in json.loads(topics or "[]"):
                temas.setdefault(t, []).append((upd or "", cid))
        return [{"topic": t, "chats": [i for _, i in sorted(v, key=lambda x: (x[0], x[1]), reverse=True)]}
                for t, v in sorted(temas.items(), key=lambda kv: (-len(kv[1]), kv[0]))]

    def delete(self, conv_id: str) -> bool:
        with self._lock:
            c = self._conn()
            try:
                cur = c.execute("DELETE FROM conversations WHERE id=?", (conv_id,))
                c.commit()
                self._fp.pop(conv_id, None)
                return cur.rowcount > 0
            finally:
                c.close()

    def delete_all(self) -> None:
        with self._lock:
            c = self._conn()
            try:
                c.execute("DELETE FROM conversations")
                c.commit()
                self._fp.clear()
            finally:
                c.close()

    # ── lectura ─────────────────────────────────────────────────────────────
    def _rebuild_conv(self, row: sqlite3.Row | tuple, msgs: list[dict]) -> dict:
        cid, title, created, updated, project, fav, extra = row
        conv: dict = json.loads(extra or "{}")
        conv["id"] = cid
        for k, v in (("title", title), ("createdAt", created), ("updatedAt", updated), ("projectId", project)):
            if v is not None:
                conv[k] = v
        if fav is not None:
            conv["favorite"] = bool(fav)
        conv["messages"] = msgs
        return conv

    def _load_messages(self, c: sqlite3.Connection, where: str, params: tuple) -> dict[str, list[dict]]:
        atts: dict[int, dict] = {}
        for seq, kind, data in c.execute(
                f"""SELECT a.message_seq, a.kind, a.data FROM attachments a JOIN messages m ON m.seq=a.message_seq
                    WHERE {where} ORDER BY a.message_seq, a.kind, a.idx""", params):  # nosec B608 — `where` es interno; los valores van en params
            d = atts.setdefault(seq, {"images": [], "files": []})
            d["images" if kind == "image" else "files"].append(data if kind == "image" else json.loads(data))
        out: dict[str, list[dict]] = {}
        for seq, cid, msg_id, role, content, ts, body in c.execute(
                f"SELECT seq, conversation_id, msg_id, role, content, timestamp, body FROM messages m WHERE {where} ORDER BY conversation_id, idx",  # nosec B608 — solo interpola constantes internas; los valores van como parámetros
                params):
            m: dict = json.loads(body or "{}")
            for k, v in (("id", msg_id), ("role", role), ("timestamp", ts)):
                if v is not None:
                    m[k] = v
            m["content"] = m.pop("_content_raw") if "_content_raw" in m else content
            if "_att_raw" in m:
                m["attachments"] = m.pop("_att_raw")
            elif seq in atts or "_att_keys" in m:
                a = atts.get(seq, {"images": [], "files": []})
                claves = m.pop("_att_keys", ["images", "files"])
                att = {k: a[k] for k in claves if k in a}
                att.update(m.pop("_att_extra", {}) or {})
                m["attachments"] = att
            elif "_att_extra" in m:
                m["attachments"] = m.pop("_att_extra")
            m.pop("_att_keys", None)
            out.setdefault(cid, []).append(m)
        return out

    def list_conversations(self) -> list[dict]:
        c = self._conn()
        try:
            msgs = self._load_messages(c, "1=1", ())
            rows = c.execute("""SELECT id, title, created_at, updated_at, project_id, favorite, extra
                                FROM conversations ORDER BY position, rowid""").fetchall()
            return [self._rebuild_conv(r, msgs.get(r[0], [])) for r in rows]
        finally:
            c.close()

    def get(self, conv_id: str) -> dict | None:
        c = self._conn()
        try:
            r = c.execute("""SELECT id, title, created_at, updated_at, project_id, favorite, extra
                             FROM conversations WHERE id=?""", (conv_id,)).fetchone()
            if not r:
                return None
            msgs = self._load_messages(c, "m.conversation_id=?", (conv_id,))
            return self._rebuild_conv(r, msgs.get(conv_id, []))
        finally:
            c.close()

    def summaries(self) -> list[dict]:
        c = self._conn()
        try:
            return [{"id": i, "title": _full_title(t, first), "createdAt": ca, "updatedAt": ua, "projectId": p,
                     "favorite": None if f is None else bool(f), "messages": n}
                    for i, t, ca, ua, p, f, n, first in c.execute(
                        """SELECT c.id, c.title, c.created_at, c.updated_at, c.project_id, c.favorite,
                                  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id),
                                  CASE WHEN c.title LIKE '%…' THEN (SELECT substr(m.content, 1, 400) FROM messages m
                                    WHERE m.conversation_id=c.id AND m.role='user' ORDER BY m.idx LIMIT 1) END
                           FROM conversations c ORDER BY c.position, c.rowid""")]
        finally:
            c.close()

    # ── búsqueda (FTS5 + BM25) ──────────────────────────────────────────────
    def search(self, prompt: str, *, excluir: list[str] | None = None, k: int = 2,
               max_chars: int = 600) -> list[dict]:
        """Fragmentos de conversaciones anteriores relevantes para `prompt`.

        Mismo contrato que memory.structure.search_past_chats: pregunta + respuesta
        del turno con más palabras en común; descarta los mensajes de `excluir`.
        """
        from app.memory.structure import _palabras
        claves = {_sin_acentos(w) for w in _palabras(prompt)}
        if not claves:
            return []
        excluir_set = {(e or "").strip()[:200] for e in (excluir or [])}
        c = self._conn()
        try:
            hits: list[tuple[str, int, float]] = []          # (conversation_id, idx, rank)
            if self.has_fts:
                consulta = " OR ".join(f'"{t}"' for t in sorted(claves))
                try:
                    for cid, idx, rank in c.execute(
                            """SELECT m.conversation_id, m.idx, bm25(messages_fts) FROM messages_fts
                               JOIN messages m ON m.seq = messages_fts.rowid
                               WHERE messages_fts MATCH ? ORDER BY bm25(messages_fts) LIMIT 200""", (consulta,)):
                        hits.append((cid, idx, rank))
                except sqlite3.OperationalError:
                    hits = []
            else:
                for t in sorted(claves):
                    for cid, idx in c.execute("SELECT conversation_id, idx FROM messages WHERE content LIKE ? LIMIT 200",
                                              (f"%{t}%",)):
                        hits.append((cid, idx, 0.0))
            candidatos, vistos = [], set()
            for cid, idx, rank in hits:
                fila = c.execute("SELECT role, content FROM messages WHERE conversation_id=? AND idx=?", (cid, idx)).fetchone()
                if not fila:
                    continue
                if fila[0] != "user":                          # acierto en la respuesta → su pregunta es el turno anterior
                    prev = c.execute("SELECT idx FROM messages WHERE conversation_id=? AND role='user' AND idx<? "
                                     "ORDER BY idx DESC LIMIT 1", (cid, idx)).fetchone()
                    if not prev:
                        continue
                    idx = prev[0]
                if (cid, idx) in vistos:
                    continue
                vistos.add((cid, idx))
                user = c.execute("SELECT content FROM messages WHERE conversation_id=? AND idx=?", (cid, idx)).fetchone()[0] or ""
                if user.strip()[:200] in excluir_set:
                    continue
                resp = c.execute("SELECT content FROM messages WHERE conversation_id=? AND idx=? AND role='assistant'",
                                 (cid, idx + 1)).fetchone()
                texto = f"{user} {resp[0] if resp else ''}"
                puntos = len(claves & {_sin_acentos(w) for w in _palabras(texto)})
                if puntos >= max(1, round(len(claves) * 0.4)):
                    t, ca = c.execute("SELECT title, created_at FROM conversations WHERE id=?", (cid,)).fetchone()
                    candidatos.append((puntos, rank, {"title": t or "", "date": ca or "",
                                                      "user": user[:250],
                                                      "assistant": (resp[0] if resp else "")[:max_chars]}))
            candidatos.sort(key=lambda x: (-x[0], x[1]))
            return [x[2] for x in candidatos[:k]]
        finally:
            c.close()

    # ── búsqueda para la persona (9.6.2): con filtros, fragmentos resaltados y sin tocar lo borrado ──────
    def search_history(self, query: str, *, project_id: str | None = None, since: str | None = None, until: str | None = None,
                       role: str | None = None, limit: int = 20, offset: int = 0) -> dict:
        """Busca en TODO el historial. Todas las palabras deben aparecer (AND) y las de 3 o más letras cuentan como prefijo («presup» → «presupuesto»).
        Sin tildes: «accion» encuentra «acción» (tokenizador `unicode61 remove_diacritics`). `since`/`until` son fechas ISO (AAAA-MM-DD…)
        comparadas con la fecha de cada mensaje (o, si no la tiene, la de la conversación). Lo borrado no aparece: los disparadores FTS
        lo quitan del índice. Las conversaciones en incógnito nunca llegan a guardarse, así que tampoco aparecen."""
        from app.memory.structure import _palabras
        terms = [t for t in dict.fromkeys(_sin_acentos(w) for w in _palabras(query))]
        if not terms:
            return {"results": [], "total": 0, "query": query, "status": "skipped", "reason_code": "empty_query"}
        limit = max(1, min(int(limit), 100))
        c = self._conn()
        try:
            where, args = [], []
            if project_id == "":                                     # NEW-10: fuera de un proyecto, solo chats sin proyecto
                where.append("(c.project_id IS NULL OR c.project_id = '')")
            elif project_id is not None:
                where.append("c.project_id = ?"); args.append(project_id)
            if role in ("user", "assistant"):
                where.append("m.role = ?"); args.append(role)
            date = "COALESCE(NULLIF(m.timestamp, ''), c.updated_at, c.created_at, '')"
            if since:
                where.append(f"{date} >= ?"); args.append(str(since))
            if until:
                where.append(f"{date} <= ?"); args.append(str(until) + ("\uffff" if len(str(until)) <= 10 else ""))
            extra = (" AND " + " AND ".join(where)) if where else ""
            if self.has_fts:
                q = " ".join(f'"{t}"*' if len(t) >= 3 else f'"{t}"' for t in terms)
                base = f"FROM messages_fts JOIN messages m ON m.seq = messages_fts.rowid JOIN conversations c ON c.id = m.conversation_id WHERE messages_fts MATCH ?{extra}"
                try:
                    total = c.execute(f"SELECT COUNT(*) {base}", (q, *args)).fetchone()[0]
                    rows = c.execute(
                        f"SELECT c.id, c.title, c.project_id, {date}, m.idx, m.role, snippet(messages_fts, 0, '«', '»', '…', 14) {base} "
                        f"ORDER BY bm25(messages_fts), m.seq DESC LIMIT ? OFFSET ?", (q, *args, limit, int(offset))).fetchall()
                except sqlite3.OperationalError:              # NEW-22: un fallo de la consulta NO es «sin coincidencias»
                    return {"results": [], "total": 0, "query": query, "status": "unavailable", "reason_code": "query_failed"}
            else:                                                     # SQLite sin FTS5: cae a LIKE (sin tildes no garantizado)
                like = " AND ".join("m.content LIKE ?" for _ in terms)
                base = f"FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE {like}{extra}"
                la = [f"%{t}%" for t in terms]
                total = c.execute(f"SELECT COUNT(*) {base}", (*la, *args)).fetchone()[0]
                rows = c.execute(f"SELECT c.id, c.title, c.project_id, {date}, m.idx, m.role, substr(m.content, 1, 200) {base} "
                                 f"ORDER BY m.seq DESC LIMIT ? OFFSET ?", (*la, *args, limit, int(offset))).fetchall()
            return {"results": [{"conversation_id": r[0], "title": r[1] or "", "project_id": r[2], "date": r[3] or "", "idx": r[4],
                                 "role": r[5], "snippet": r[6] or ""} for r in rows], "total": total, "query": query,
                    "status": "found" if rows else "no_match"}
        finally:
            c.close()


# ── Arranque: migraciones + importación del JSON antiguo ───────────────────
def import_legacy_ui_state(store: ChatStore, ui_state_path: Path, backups_dir: Path) -> int:
    """Pasa `andromeda_conversations` de ui_state.json a SQLite, una sola vez.

    Antes copia el JSON completo a `backups_dir`. Si la base ya tiene chats no
    hace nada (nunca mezcla ni duplica). Devuelve cuántas conversaciones importó.
    """
    import datetime
    import shutil
    ui_state_path = Path(ui_state_path)
    if store.count() > 0 or not ui_state_path.exists():
        return 0
    try:
        data = json.loads(ui_state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, dict):                         # QA-10: un JSON válido que no es un objeto (lista, texto, null)
        return 0
    convs = data.get(CONV_KEY)
    if not isinstance(convs, list) or not convs:
        return 0
    backups_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ui_state_path, backups_dir / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-ui_state.json")
    fallidas: list = []
    try:
        n = store.replace_all(convs)                       # camino normal: todo o nada
    except Exception:                                     # noqa: BLE001 — QA-10: una conversación corrupta no deja a las demás sin importar
        n, fallidas = store.import_each(convs)
    if n == 0:
        return 0
    data.pop(CONV_KEY, None)
    data[CONV_KEY + "_migrated"] = n
    if fallidas:
        import logging
        logging.getLogger("andromeda.chats").warning("%d conversaciones no se pudieron importar y se conservan en ui_state.json", len(fallidas))
        data[CONV_KEY + "_no_importadas"] = fallidas
    from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
    texto = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        texto.encode("utf-8")
    except UnicodeEncodeError:                            # QA-10: sustitutos UTF-16 sueltos de un JSON mal escapado: se guardan escapados
        texto = json.dumps(data, ensure_ascii=True, indent=2)
    _awt(ui_state_path, texto)
    return n


def init_chat_store(app, data_dir: Path):
    """Crea el almacén, aplica migraciones (copia previa) e importa el JSON antiguo."""
    import logging
    from app.data.migration_runner import run_migrations
    log = logging.getLogger("andromeda.chats")
    db = Path(data_dir) / "chats.db"
    res = run_migrations(db, CHAT_MIGRATIONS, backup_root=Path(data_dir) / "backups")
    store = ChatStore(db)
    app.state.chat_store = store
    if not res.ok:
        app.state.read_only_reason = res.error
        log.error(res.error)
        return store
    try:
        n = import_legacy_ui_state(store, Path(data_dir) / "ui_state.json", Path(data_dir) / "backups")
        if n:
            log.info("Conversaciones importadas a SQLite: %d", n)
    except Exception as exc:                          # noqa: BLE001
        app.state.read_only_reason = f"no se pudieron importar las conversaciones: {exc}"
        log.error(app.state.read_only_reason)
    return store
