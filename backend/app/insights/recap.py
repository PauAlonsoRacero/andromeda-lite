"""recap.py — «Tu resumen» (semana / mes / año): qué has hecho con Andromeda, calculado en local sin llamar a ningún modelo.

Solo lee tus conversaciones guardadas (las de incógnito nunca se guardan). No hay perfilado ni conclusiones sobre ti: son
recuentos (mensajes, días activos, horas, modelos) y las palabras más repetidas en TUS mensajes, para que tú saques lo que quieras.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone

RANGES = {"7d": 7, "30d": 30, "365d": 365}
MAX_MESSAGES = 50_000
MAX_CHARS = 2000
TOP_TERMS = 12
_WORD = re.compile(r"[a-záéíóúüñçàèìòùâêîôûäöß·]{4,}", re.I)
_STOP = set("""
para pero como esto esta este esos esas está están tiene tengo tienes quiero puedes puedo hacer hola gracias porque cuando donde
sobre entre desde hasta también solo sólo cada todo todos todas algo nada muy más menos otro otra otros otras ahora luego aquí
that this with from have what your about there which would could should please thanks hello just like into when then them they
than been were will where while also only some more most make need want does dont cant
und nicht eine einen eines einer dass auch aber oder wenn dann wird sind habe haben kann mein dein sich noch schon sehr bitte danke
pour dans avec sans plus être avoir fait faire cette cela comme mais très aussi bonjour merci peux veux
amb per què això aquest aquesta tinc vull pots fer com més molt també gràcies hola
""".split())


def _norm(w: str) -> str:
    return unicodedata.normalize("NFC", w.lower())


def _parse(ts) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def longest_streak(days: set) -> int:
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev is not None and (d - prev).days == 1 else 1
        best = max(best, run)
        prev = d
    return best


def recap(chat_store, range_key: str = "30d", tz_offset_min: int = 0, now: datetime | None = None) -> dict:
    """`tz_offset_min` = minutos que hay que RESTAR a UTC para la hora local (como `Date.getTimezoneOffset()` del navegador)."""
    days = RANGES.get(range_key)
    if days is None:
        raise ValueError("rango no válido (7d, 30d, 365d)")
    tz_offset_min = max(-14 * 60, min(14 * 60, int(tz_offset_min)))
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = now - timedelta(days=days)
    conn = chat_store._conn()
    try:
        rows = conn.execute("""SELECT m.conversation_id, m.role, m.content, m.timestamp, m.model, c.title
                               FROM messages m JOIN conversations c ON c.id = m.conversation_id
                               WHERE m.timestamp >= ? AND m.role IN ('user','assistant')
                               ORDER BY m.timestamp LIMIT ?""", (start.isoformat().replace("+00:00", "Z"), MAX_MESSAGES)).fetchall()
    finally:
        conn.close()
    shift = timedelta(minutes=-tz_offset_min)
    per_day: Counter = Counter()
    per_hour = [0] * 24
    convs: dict[str, dict] = {}
    models: Counter = Counter()
    terms: Counter = Counter()
    user_n = asst_n = user_chars = 0
    for cid, role, content, ts, model, title in rows:
        dt = _parse(ts)
        if dt is None:
            continue
        local = dt + shift
        per_day[local.date()] += 1
        c = convs.setdefault(cid, {"id": cid, "title": title or "", "n": 0})
        c["n"] += 1
        if role == "user":
            user_n += 1
            text = (content or "")[:MAX_CHARS]
            user_chars += len(text)
            per_hour[local.hour] += 1
            for w in _WORD.findall(text):
                w = _norm(w)
                if w not in _STOP:
                    terms[w] += 1
        else:
            asst_n += 1
            if model:
                models[model] += 1
    active = set(per_day)
    busiest = max(per_day.items(), key=lambda kv: kv[1]) if per_day else None
    first_local = (start + shift).date()
    series = []
    for i in range(min(days, 90) if days > 90 else days):
        d = (now + shift).date() - timedelta(days=(min(days, 90) if days > 90 else days) - 1 - i)
        series.append({"date": d.isoformat(), "n": per_day.get(d, 0)})
    return {
        "range": range_key, "days": days, "from": first_local.isoformat(), "to": (now + shift).date().isoformat(),
        "conversations": len(convs), "messages": {"user": user_n, "assistant": asst_n},
        "active_days": len(active), "longest_streak": longest_streak(active),
        "busiest_day": {"date": busiest[0].isoformat(), "n": busiest[1]} if busiest else None,
        "avg_user_chars": round(user_chars / user_n) if user_n else 0,
        "per_day": series, "per_hour": per_hour,
        "top_terms": [{"term": t, "n": n} for t, n in terms.most_common(TOP_TERMS) if n >= 2],
        "top_conversations": sorted(convs.values(), key=lambda c: -c["n"])[:5],
        "models": [{"model": m, "n": n} for m, n in models.most_common(5)],
    }
