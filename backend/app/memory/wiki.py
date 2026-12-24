"""memory/wiki.py — NEW-36: wiki nocturna (páginas de resumen por tema, persona o proyecto, con procedencia).

Evita releer el historial bruto: cada noche, SOLO con consentimiento y sobre las fuentes que la persona eligió
(conversaciones guardadas y archivos locales: correos .eml/.mbox exportados, actas o transcripciones de reuniones, notas),
se generan páginas con enlaces a cada fuente, su huella y su fecha.

  · Las páginas son DERIVADOS y PROPUESTAS: una página nueva o un cambio queda en `draft` hasta que la persona lo aprueba;
    solo lo publicado (o editado por la persona) se usa en las consultas.
  · Procedencia viva: al consultar o regenerar se comprueba cada fuente. Si una fuente se borra, se revoca (se quita de las
    fuentes elegidas) o se deshace la siembra que la trajo, la página queda `invalid` y deja de usarse.
  · Sin autocorroboración: una página nunca es fuente de otra página ni de la memoria; editarla no añade apoyo (sus fuentes
    siguen siendo las mismas) y la siguiente regeneración no pisa lo editado (lo marca `stale` si la fuente cambió).
  · Ámbitos: cada página lleva el ámbito de la configuración (global o `project:<id>`); la búsqueda usa las mismas reglas que
    la memoria. Las conversaciones en incógnito no se guardan y no pueden ser fuente.
  · Presupuesto: sin modelo el resumen es extractivo (frases con más términos frecuentes). Con «extracción con modelo»
    activada y el presupuesto de fondo libre se puede pasar `model_fn` (resumen breve); la procedencia no cambia.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import Counter
from pathlib import Path

DIR = "wiki"
MAX_PAGES = 400
MAX_SOURCES = 200
MAX_FILE = 1024 * 1024
_lock = threading.RLock()
_STOP = set("""a al algo como con de del el ella ellos en era es esa ese esta este esto fue ha hay la las le lo los me mi muy no
nos o para pero por que se si sin sobre su sus te tu un una uno y ya the and for that this with you are was have from not but
what all can will your about would there their which when them then than into just like also only some more very""".split())


def _dir(data_dir) -> Path:
    return Path(data_dir) / DIR


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(p: Path, data) -> None:
    from app.platform_support.fsutil import atomic_write_text
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(data, ensure_ascii=False, indent=1))


# ── configuración ────────────────────────────────────────────────────────────────
DEFAULT_CONFIG = {"consent": False, "sources": [], "scope": "global", "hour": 3, "last_run": ""}


def load_config(data_dir) -> dict:
    d = _load(_dir(data_dir) / "config.json", {})
    return {**DEFAULT_CONFIG, **(d if isinstance(d, dict) else {})}


def save_config(data_dir, changes: dict) -> dict:
    cfg = load_config(data_dir)
    if "consent" in changes:
        if not isinstance(changes["consent"], bool):
            raise ValueError("consent")
        cfg["consent"] = changes["consent"]
    if "hour" in changes:
        h = changes["hour"]
        if isinstance(h, bool) or not isinstance(h, int) or not 0 <= h <= 23:
            raise ValueError("hour")
        cfg["hour"] = h
    if "scope" in changes:
        s = str(changes["scope"] or "")
        if not (s == "global" or (s.startswith("project:") and 8 < len(s) <= 90)):
            raise ValueError("scope")
        cfg["scope"] = s
    if "sources" in changes:
        src = changes["sources"]
        if not isinstance(src, list) or len(src) > MAX_SOURCES:
            raise ValueError("sources")
        limpias = []
        for x in src:
            if not isinstance(x, dict) or x.get("kind") not in ("chat", "file") or not str(x.get("ref") or "").strip():
                raise ValueError("sources")
            if x["kind"] == "file" and not Path(str(x["ref"])).is_absolute():
                raise ValueError("sources")
            limpias.append({"kind": x["kind"], "ref": str(x["ref"])[:500]})
        quitadas = {f"{s['kind']}:{s['ref']}" for s in cfg["sources"]} - {f"{s['kind']}:{s['ref']}" for s in limpias}
        cfg["sources"] = limpias
        for q in quitadas:                               # revocar una fuente retira sus derivados
            invalidate_source(data_dir, q, exact=True)
    _save(_dir(data_dir) / "config.json", cfg)
    return cfg


# ── lectura de fuentes ───────────────────────────────────────────────────────────
def _fp(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8", "replace")).hexdigest()[:16]


def _read_source(src: dict, chat_store) -> dict | None:
    """{text, title, date, people, project} o None si la fuente ya no existe."""
    if src["kind"] == "chat":
        conv = chat_store.get(src["ref"]) if chat_store is not None else None
        if not conv or conv.get("incognito"):
            return None
        msgs = [m for m in conv.get("messages") or [] if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
        texto = "\n".join(str(m.get("content") or "") for m in msgs)
        fecha = str(conv.get("updated") or conv.get("updatedAt") or conv.get("created") or "")[:10]
        return {"text": texto, "title": str(conv.get("title") or src["ref"])[:120], "date": fecha, "people": [],
                "project": str(conv.get("project_id") or conv.get("projectId") or "")}
    p = Path(src["ref"])
    try:
        if not p.is_file() or p.is_symlink() or p.stat().st_size > MAX_FILE:
            return None
        raw = p.read_text(encoding="utf-8", errors="replace")
        fecha = time.strftime("%Y-%m-%d", time.gmtime(p.stat().st_mtime))
    except OSError:
        return None
    people: list[str] = []
    cuerpo = raw
    if p.suffix.lower() == ".eml" or re.match(r"(From|To|Subject|Date):", raw[:200]):
        import email
        import email.policy
        import email.utils
        msg = email.message_from_string(raw, policy=email.policy.default)
        for h in ("From", "To", "Cc"):
            people += [n or a for n, a in email.utils.getaddresses([str(x) for x in msg.get_all(h, [])]) if n or a]
        try:
            b = msg.get_body(preferencelist=("plain",))
            cuerpo = b.get_content() if b is not None else raw
        except Exception:                               # noqa: BLE001
            cuerpo = raw
    else:                                               # acta o transcripción: «Nombre: texto»
        people += [m.group(1) for m in re.finditer(r"(?m)^\s*([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?: [A-ZÁÉÍÓÚÑ][\wáéíóúñ]+)?)\s*:\s+\S", raw)]
    from app.security.untrusted_text import split_clean
    lineas, _ign = split_clean(cuerpo)                  # nada de instrucciones ocultas en un resumen
    return {"text": "\n".join(lineas), "title": p.name, "date": fecha, "people": sorted(set(people))[:10], "project": ""}


def _frases(texto: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", texto or "") if 25 <= len(s.strip()) <= 300]


def _terms(t: str) -> list[str]:
    return [w for w in re.findall(r"[a-záéíóúñü0-9]{3,}", (t or "").lower()) if w not in _STOP]


def _extractivo(partes: list[tuple[int, str]], n: int = 6) -> str:
    """Frases con más términos frecuentes del conjunto, cada una con su cita [n] a la fuente."""
    freq = Counter(w for _, t in partes for w in _terms(t))
    cand = []
    for i, t in partes:
        for f in _frases(t):
            ws = _terms(f)
            if ws:
                cand.append((sum(freq[w] for w in set(ws)) / (len(set(ws)) ** 0.5), i, f))
    cand.sort(key=lambda x: -x[0])
    vistos, out = set(), []
    for _, i, f in cand:
        if f.lower() in vistos:
            continue
        vistos.add(f.lower())
        out.append(f"- {f} [{i + 1}]")
        if len(out) >= n:
            break
    return "\n".join(out)


# ── páginas ──────────────────────────────────────────────────────────────────────
def pages(data_dir) -> list[dict]:
    d = _load(_dir(data_dir) / "pages.json", [])
    return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []


def _save_pages(data_dir, items: list[dict]) -> None:
    _save(_dir(data_dir) / "pages.json", items[-MAX_PAGES:])


def _source_ok(s: dict, chat_store) -> bool:
    r = _read_source({"kind": s["kind"], "ref": s["ref"]}, chat_store)
    return r is not None


def build(data_dir, chat_store, *, now: float | None = None, model_fn=None) -> dict:
    """Regenera borradores a partir de las fuentes elegidas. No publica nada. Devuelve recuentos."""
    cfg = load_config(data_dir)
    if not cfg["consent"]:
        return {"skipped": "no_consent", "drafts": 0, "invalidated": 0}
    now = now or time.time()
    grupos: dict[tuple[str, str], list[dict]] = {}
    for src in cfg["sources"]:
        r = _read_source(src, chat_store)
        if r is None or not r["text"].strip():
            continue
        entrada = {"kind": src["kind"], "ref": src["ref"], "fp": _fp(r["text"]), "date": r["date"], "title": r["title"], "_text": r["text"]}
        if r["project"]:
            grupos.setdefault(("project", r["project"]), []).append(entrada)
        elif r["people"]:
            for per in r["people"][:3]:
                grupos.setdefault(("person", per), []).append(entrada)
        else:
            grupos.setdefault(("topic", r["title"]), []).append(entrada)
    with _lock:
        items = pages(data_dir)
        por_id = {p["id"]: p for p in items}
        borradores = 0
        for (kind, key), fuentes in grupos.items():
            pid = "wk_" + hashlib.sha256(f"{cfg['scope']}|{kind}|{key}".encode()).hexdigest()[:12]
            fuentes = fuentes[:20]
            huella = _fp("|".join(f["fp"] for f in fuentes))
            cuerpo = _extractivo([(i, f["_text"]) for i, f in enumerate(fuentes)])
            if model_fn is not None:
                try:
                    cuerpo = str(model_fn(cuerpo) or cuerpo)
                except Exception:                       # noqa: BLE001 — sin modelo: se queda el extractivo
                    pass
            fuentes_pub = [{k: v for k, v in f.items() if not k.startswith("_")} for f in fuentes]
            titulo = {"project": f"Proyecto {key}", "person": key, "topic": key}[kind]
            p = por_id.get(pid)
            if p is None:
                p = {"id": pid, "kind": kind, "title": titulo, "scope": cfg["scope"], "body": "", "sources": [], "status": "proposed",
                     "fp": "", "created": now, "edited": False}
                items.append(p)
                por_id[pid] = p
            if p["fp"] == huella and p["status"] in ("published", "edited"):
                continue
            if p.get("edited"):                         # lo que la persona corrigió no se pisa: solo se avisa
                p["stale"] = p["fp"] != huella
                continue
            p["draft"] = {"body": cuerpo, "sources": fuentes_pub, "fp": huella, "generated": now}
            if p["status"] in ("invalid", "rejected"):
                p["status"] = "proposed"
            borradores += 1
        inval = _revalidate(items, chat_store)
        _save_pages(data_dir, items)
        cfg["last_run"] = time.strftime("%Y-%m-%d", time.localtime(now))
        _save(_dir(data_dir) / "config.json", cfg)
    return {"drafts": borradores, "invalidated": inval}


def _revalidate(items: list[dict], chat_store) -> int:
    n = 0
    for p in items:
        if p["status"] in ("published", "edited") and p.get("sources"):
            if not all(_source_ok(s, chat_store) for s in p["sources"]):
                p.update(status="invalid", invalid_reason="source_removed")
                n += 1
    return n


def invalidate_source(data_dir, ref_prefix: str, *, exact: bool = False) -> int:
    """Retira las páginas que se apoyan en una fuente (`kind:ref`, o un prefijo como `seed:<id>`)."""
    with _lock:
        items = pages(data_dir)
        n = 0
        for p in items:
            refs = [f"{s['kind']}:{s['ref']}" for s in (p.get("sources") or []) + ((p.get("draft") or {}).get("sources") or [])]
            if any((r == ref_prefix) if exact else r.startswith(ref_prefix) for r in refs if r) and p["status"] != "invalid":
                p.update(status="invalid", invalid_reason="source_revoked")
                p.pop("draft", None)
                n += 1
        if n:
            _save_pages(data_dir, items)
    return n


def purge_scope(data_dir, scope: str) -> int:
    """AND-58: elimina las páginas del ámbito `project:<id>` (al borrar el proyecto). Devuelve cuántas."""
    if not (isinstance(scope, str) and scope.startswith("project:") and 8 < len(scope) <= 90):
        raise ValueError("ámbito de proyecto no válido")
    with _lock:
        items = pages(data_dir)
        quedan = [p for p in items if (p.get("scope") or "global") != scope]
        if len(quedan) != len(items):
            _save_pages(data_dir, quedan)
        return len(items) - len(quedan)


def _update(data_dir, pid: str, fn) -> dict | None:
    with _lock:
        items = pages(data_dir)
        p = next((x for x in items if x["id"] == pid), None)
        if p is None:
            return None
        fn(p)
        _save_pages(data_dir, items)
        return p


def approve(data_dir, pid: str) -> dict | None:
    def f(p):
        d = p.pop("draft", None)
        if d:
            p.update(body=d["body"], sources=d["sources"], fp=d["fp"], generated=d["generated"], status="published", edited=False,
                     stale=False)
    return _update(data_dir, pid, f)


def reject(data_dir, pid: str) -> dict | None:
    def f(p):
        p.pop("draft", None)
        if p["status"] == "proposed":
            p["status"] = "rejected"
    return _update(data_dir, pid, f)


def edit(data_dir, pid: str, body: str) -> dict | None:
    """Corrección de la persona: sustituye el texto, conserva las MISMAS fuentes (no se autocorrobora) y no toca la memoria."""
    def f(p):
        p.update(body=body[:20_000], status="edited" if p["status"] != "invalid" else "invalid", edited=True, edited_at=time.time())
        p.pop("draft", None)
    return _update(data_dir, pid, f)


def _visible(page_scope: str, scope: str | None) -> bool:
    from app.memory.store import _scope_visible
    return _scope_visible(page_scope, None if scope in (None, "global") else scope)


def search(data_dir, query: str, *, scope: str | None = None, k: int = 5, chat_store=None):
    """Páginas publicadas o editadas del ámbito, con sus fuentes (contrato NEW-22). Una página cuya fuente ya no existe se
    retira en ese momento y no se devuelve."""
    from app.memory.recall import RecallResult, found_or_empty, query_ref
    qref, alcance = query_ref(query), scope or "global"
    if not (query or "").strip():
        return RecallResult("skipped", [], "empty_query", alcance, qref, False, False)
    q = set(_terms(query))
    with _lock:
        items = pages(data_dir)
        inval = _revalidate(items, chat_store)
        if inval:
            _save_pages(data_dir, items)
    cand = []
    for p in items:
        if p["status"] not in ("published", "edited") or not _visible(p.get("scope") or "global", scope):
            continue
        t = set(_terms(p["title"] + " " + p["body"]))
        s = len(q & t)
        if s:
            cand.append((s, p))
    cand.sort(key=lambda x: -x[0])
    out = [{"id": p["id"], "title": p["title"], "kind": p["kind"], "body": p["body"], "scope": p.get("scope") or "global",
            "edited": bool(p.get("edited")), "belief": "derived", "generated": p.get("generated"),
            "sources": [{"n": i + 1, "kind": s["kind"], "ref": s["ref"], "title": s.get("title"), "date": s.get("date"),
                         "open": f"/api/wiki/pages/{p['id']}/sources/{i + 1}"} for i, s in enumerate(p.get("sources") or [])]}
           for _, p in cand[:k]]
    return found_or_empty(out, scope=alcance, qref=qref)


def open_source(data_dir, pid: str, n: int, chat_store) -> dict | None:
    p = next((x for x in pages(data_dir) if x["id"] == pid), None)
    if p is None or not 1 <= n <= len(p.get("sources") or []):
        return None
    s = p["sources"][n - 1]
    r = _read_source(s, chat_store)
    if r is None:
        invalidate_source(data_dir, f"{s['kind']}:{s['ref']}", exact=True)
        return {"available": False, "kind": s["kind"], "ref": s["ref"]}
    return {"available": True, "kind": s["kind"], "ref": s["ref"], "title": r["title"], "date": r["date"], "text": r["text"][:20_000],
            "changed": _fp(r["text"]) != s.get("fp")}


# ── trabajo nocturno ────────────────────────────────────────────────────────────
async def nightly_tick(app, *, now: float | None = None) -> dict | None:
    """Una vez al día, a la hora elegida, con consentimiento, en reposo y con el presupuesto de fondo libre."""
    import asyncio
    from app.observability import activity
    from app.platform_support import paths
    from app.core.resource_budget import BUDGET
    dd = paths.data_dir()
    cfg = load_config(dd)
    now = now or time.time()
    lt = time.localtime(now)
    if not cfg["consent"] or lt.tm_hour != cfg["hour"] or cfg["last_run"] == time.strftime("%Y-%m-%d", lt):
        return None
    if activity.idle_seconds() < 180:
        return None
    lease = BUDGET.try_background("wiki")
    if lease is None:
        return None
    try:
        return await asyncio.to_thread(build, dd, getattr(app.state, "chat_store", None), now=now)
    finally:
        lease.release()
