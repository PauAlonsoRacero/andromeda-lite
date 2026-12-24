"""research/batch.py — investigación por lotes recuperable (P73).

Un lote = N elementos (p. ej. «para cada empresa: sede, plantilla, año de fundación») con un esquema de salida común.
  · Identidad estable: id = sha256(clave normalizada)[:12]; repetir el lote no duplica elementos.
  · Estado por elemento: pending | running | done | invalid | failed | unknown. Tras un reinicio, «running» → «unknown»
    (no se sabe si terminó); al reanudar se reintenta SOLO porque investigar es de solo lectura (`safe_retry`).
  · Checkpoint atómico (tmp + replace) DESPUÉS de cada elemento: lo hecho no se repite al reanudar.
  · Concurrencia configurable; por defecto 1 (secuencial: un solo LLM cargado). `resource_ok()` baja a 1 si hay saturación.
  · Reintentos limitados (`max_retries`) y solo para operaciones seguras.
  · Procedencia: cada valor lleva el índice de su fuente; un valor sin fuente no pasa la validación.
  · Fuentes deduplicadas por política explícita: "url" (normaliza esquema, fragmento, barra final y utm_*) o "none".
  · Cobertura, validación y síntesis separadas; el informe enumera pendientes, fallidos y contradicciones, y NUNCA afirma
    cobertura total si queda algo sin completar.
El `worker(item)` devuelve {"claims":[{"campo","valor","fuente":{"url","title","quote"}}]}. `deep_worker` lo implementa con
`research.deep` (calidad con modelos reales NO medida).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ESTADOS = ("pending", "running", "done", "invalid", "failed", "unknown")


def item_id(key: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", key.strip().lower()).encode()).hexdigest()[:12]


def norm_url(u: str) -> str:
    p = urlsplit(u.strip())
    q = urlencode([(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith("utm_")])
    return urlunsplit((p.scheme.lower().replace("http", "https", 1) if p.scheme == "http" else p.scheme.lower(),
                       p.netloc.lower().removeprefix("www."), p.path.rstrip("/") or "/", q, ""))


class BatchStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict | None:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(self, st: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(self.path, json.dumps(st, ensure_ascii=False))


def new_batch(keys: list[str], fields: list[str], *, required: list[str] | None = None, dedupe: str = "url") -> dict:
    if dedupe not in ("url", "none"):
        raise ValueError("dedupe: url | none")
    items, vistos = [], set()
    for k in keys:
        i = item_id(k)
        if k.strip() and i not in vistos:
            vistos.add(i)
            items.append({"id": i, "key": k.strip()[:200], "status": "pending", "attempts": 0, "values": {},
                          "contradictions": {}, "missing": [], "error": None})
    return {"version": 1, "fields": list(fields), "required": list(required if required is not None else fields),
            "dedupe": dedupe, "sources": [], "items": items, "status": "pending", "created": time.time()}


def recover(st: dict) -> dict:
    """Tras reinicio: lo que estaba en curso pasa a «unknown» (nunca a «done»)."""
    for it in st["items"]:
        if it["status"] == "running":
            it["status"] = "unknown"
    return st


def _source(st: dict, src: dict) -> int:
    url = str(src.get("url") or "")
    if st["dedupe"] == "url" and url:
        n = norm_url(url)
        for i, s in enumerate(st["sources"]):
            if s.get("norm") == n:
                return i
    st["sources"].append({"url": url[:500], "norm": norm_url(url) if url else "", "title": str(src.get("title") or "")[:200],
                          "quote": str(src.get("quote") or "")[:300]})
    return len(st["sources"]) - 1


def validate(st: dict, it: dict, out: dict) -> None:
    """Aplica claims al elemento: valor con evidencia; varios valores distintos → contradicción; requeridos ausentes → missing."""
    por = {}
    for c in (out or {}).get("claims", [])[:100]:
        campo = c.get("campo")
        if campo not in st["fields"] or not c.get("fuente") or not str(c.get("valor", "")).strip():
            continue                                          # sin fuente no hay dato
        por.setdefault(campo, []).append((str(c["valor"]).strip()[:300], _source(st, c["fuente"])))
    it["values"], it["contradictions"] = {}, {}
    for campo, vals in por.items():
        distintos = {v.lower(): v for v, _ in vals}
        if len(distintos) == 1:
            it["values"][campo] = {"valor": vals[0][0], "fuentes": sorted({f for _, f in vals})}
        else:
            it["contradictions"][campo] = [{"valor": v, "fuente": f} for v, f in vals]
    it["missing"] = [f for f in st["required"] if f not in it["values"]]
    it["status"] = "done" if not it["missing"] else "invalid"


async def run(st: dict, worker, *, store: BatchStore | None = None, concurrency: int = 1, max_retries: int = 1,
              safe_retry: bool = True, cancel: asyncio.Event | None = None, resource_ok=lambda: True, on_item=None) -> dict:
    cancel = cancel or asyncio.Event()
    if not resource_ok():
        concurrency = 1
    sem = asyncio.Semaphore(max(1, int(concurrency)))
    lock = asyncio.Lock()
    st["status"] = "running"
    reintentables = ("pending", "unknown", "failed") if safe_retry else ("pending",)

    async def uno(it):
        async with sem:
            if cancel.is_set():
                return
            async with lock:
                it["status"], it["attempts"] = "running", it["attempts"] + 1
                if store:
                    store.save(st)
            try:
                out = await worker(dict(it))
                async with lock:
                    validate(st, it, out)
            except asyncio.CancelledError:
                it["status"] = "pending"                      # interrumpido por cancelación: se rehará al reanudar
                raise
            except Exception as exc:                          # noqa: BLE001
                async with lock:
                    it["status"], it["error"] = "failed", f"{type(exc).__name__}: {str(exc)[:120]}"
            async with lock:
                if store:
                    store.save(st)                            # checkpoint ANTES de avisar a la interfaz
            if on_item:
                try:
                    on_item(it)
                except Exception:                             # noqa: BLE001 — la UI caída no rompe el lote (ya está guardado)
                    pass

    for ronda in range(1 + max(0, max_retries)):
        pend = [it for it in st["items"] if it["status"] in reintentables and (ronda == 0 or it["attempts"] <= max_retries)]
        if not pend or cancel.is_set():
            break
        tareas = [asyncio.create_task(uno(it)) for it in pend]
        waiter = asyncio.create_task(cancel.wait())
        while tareas:
            hechas, _ = await asyncio.wait([*tareas, waiter], return_when=asyncio.FIRST_COMPLETED)
            tareas = [t for t in tareas if not t.done()]
            if waiter in hechas:
                for t in tareas:
                    t.cancel()
                await asyncio.gather(*tareas, return_exceptions=True)
                tareas = []
        waiter.cancel()
    st["status"] = "cancelled" if cancel.is_set() else ("done" if coverage(st)["complete"] else "partial")
    if store:
        store.save(st)
    return st


def coverage(st: dict) -> dict:
    c = {e: 0 for e in ESTADOS}
    for it in st["items"]:
        c[it["status"]] += 1
    n = len(st["items"])
    return {"total": n, **c, "complete": n > 0 and c["done"] == n}


def report(st: dict, synthesis: str = "") -> str:
    cov = coverage(st)
    L = ["# Informe del lote", ""]
    if cov["complete"]:
        L.append(f"Cobertura: {cov['done']}/{cov['total']} elementos completos y validados.")
    else:
        L.append(f"**Cobertura PARCIAL: {cov['done']}/{cov['total']} completos.** Pendientes {cov['pending']}, desconocidos "
                 f"{cov['unknown']}, incompletos {cov['invalid']}, fallidos {cov['failed']}. Las conclusiones no cubren el lote entero.")
    L += ["", "## Datos (con fuente)", "", "| elemento | " + " | ".join(st["fields"]) + " |", "|---" * (len(st["fields"]) + 1) + "|"]
    for it in st["items"]:
        celdas = []
        for f in st["fields"]:
            v = it["values"].get(f)
            celdas.append(f"{v['valor']} " + "".join(f"[{i + 1}]" for i in v["fuentes"]) if v else
                          ("⚠ contradicción" if f in it["contradictions"] else "—"))
        L.append(f"| {it['key']} ({it['status']}) | " + " | ".join(celdas) + " |")
    faltan = [it for it in st["items"] if it["status"] != "done"]
    if faltan:
        L += ["", "## Faltantes", ""] + [f"- {it['key']}: {it['status']}" + (f" · falta {', '.join(it['missing'])}" if it["missing"] else "")
                                           + (f" · {it['error']}" if it["error"] else "") for it in faltan]
    contra = [(it, f, vs) for it in st["items"] for f, vs in it["contradictions"].items()]
    if contra:
        L += ["", "## Contradicciones", ""] + [f"- {it['key']} · {f}: " + " vs ".join(f"«{v['valor']}» [{v['fuente'] + 1}]" for v in vs)
                                               for it, f, vs in contra]
    if synthesis:
        L += ["", "## Síntesis", "", synthesis if cov["complete"] else "(parcial) " + synthesis]
    L += ["", "## Fuentes", ""] + [f"{i + 1}. {s['title'] or s['url']} — {s['url']}" for i, s in enumerate(st["sources"])]
    return "\n".join(L) + "\n"


def deep_worker(llm, search, fetch, fields: list[str], *, budget=None):
    """Adaptador sobre research.deep (`llm(rol, prompt)`): investiga «<clave>: <campos>» y extrae claims con fuente. NO medido con modelos reales."""
    from app.research.deep import Budget, DeepResearch

    async def w(it: dict) -> dict:
        q = f"{it['key']}: {', '.join(fields)}"
        dr = DeepResearch(q, llm=llm, search=search, fetch=fetch, budget=budget or Budget(4, 4, 30_000, 180.0))
        s = await dr.run()
        fuentes = getattr(s, "sources", None) or []
        raw = await llm("extract", "Devuelve SOLO JSON {\"claims\":[{\"campo\",\"valor\",\"fuente\"}]} con fuente = número de "
                        "la lista. Solo datos presentes en las fuentes; nada inventado.\n"
                        f"Campos: {fields}\nInforme:\n{getattr(s, 'report', '')[:6000]}\nFuentes:\n" +
                        "\n".join(f"{i}. {f.get('url')}" for i, f in enumerate(fuentes)))
        try:
            d = json.loads(re.sub(r"^```(?:json)?|```$", "", str(raw).strip()))
        except ValueError:
            return {"claims": []}
        out = []
        for c in d.get("claims", []):
            try:
                f = fuentes[int(c["fuente"])]
                out.append({"campo": c["campo"], "valor": c["valor"],
                            "fuente": {"url": f.get("url"), "title": f.get("title"), "quote": str(f.get("text") or "")[:300]}})
            except (KeyError, ValueError, IndexError, TypeError):
                continue
        return {"claims": out}
    return w
