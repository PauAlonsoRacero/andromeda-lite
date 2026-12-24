"""ADV-DIAG · Motor de pruebas de modelos de «Diagnóstico avanzado».

Una prueba a la vez, en un hilo, cancelable. Cada intento se guarda (también los fallidos, con el motivo), así que nada se pierde en
silencio. Habla con Ollama por HTTP en 127.0.0.1 con la biblioteca estándar.

Detalles que importan con modelos reales:
- Modelos con razonamiento (thinking): se pide think=false para medir la respuesta; si el modelo no lo admite, se repite sin ese campo y
  el razonamiento se cuenta aparte (no se confunde con una respuesta vacía).
- Herramientas: si Ollama dice que el modelo no admite herramientas, la batería se marca «no admite» (es un hallazgo, no un error).
- Solo un LLM a la vez (regla de Lite): las pruebas cargan el modelo que se mide; al terminar no se recarga nada.
"""
from __future__ import annotations

import http.client
import json
import math
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import suites as S

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created REAL, ended REAL, state TEXT, config TEXT, done INTEGER, total INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS trials (run_id TEXT, model TEXT, kind TEXT, suite TEXT, case_id TEXT, rep INTEGER, ok INTEGER, detail TEXT,
  ttft_ms REAL, total_ms REAL, gen_tokens INTEGER, tok_s REAL, prompt_tokens INTEGER, prompt_tok_s REAL, load_ms REAL, think_chars INTEGER,
  error TEXT, extra TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS trials_run ON trials(run_id);
"""


class OllamaHTTP:
    def __init__(self, base: str, timeout: float = 300.0, loop=None) -> None:
        from app.ollama_resolver import OLLAMA_PORT
        u = urlsplit(base)
        self.base, self.loop = base, loop
        self.host, self.port, self.timeout = u.hostname or "127.0.0.1", u.port or OLLAMA_PORT, timeout

    def _slot(self, model: str | None, fn):
        """Lite: un solo LLM. Cada generación (y cada descarga) del banco espera su turno en `single_model.generation_slot`, en el bucle
        de Lite, igual que el chat: nunca genera a la vez que una conversación ni deja dos LLM cargados."""
        loop = self.loop
        if loop is None or loop.is_closed() or not loop.is_running():
            return fn()
        import asyncio

        from app.providers import single_model

        async def run():
            async with single_model.generation_slot(self.base, model):
                return await asyncio.to_thread(fn)
        return asyncio.run_coroutine_threadsafe(run(), loop).result()

    def _conn(self, timeout=None):
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout or self.timeout)

    def req(self, method: str, path: str, body: dict | None = None, timeout: float | None = None) -> tuple[int, dict]:
        c = self._conn(timeout)
        try:
            c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw or b"{}")
            except ValueError:
                return r.status, {"error": raw[:200].decode("utf-8", "replace")}
        finally:
            c.close()

    def tags(self) -> list[dict]:
        st, d = self.req("GET", "/api/tags", timeout=5)
        if st != 200:
            raise OSError(f"Ollama /api/tags HTTP {st}")
        return d.get("models") or []

    def show(self, model: str) -> dict:
        st, d = self.req("POST", "/api/show", {"model": model}, timeout=10)
        return d if st == 200 else {}

    def unload(self, model: str) -> None:
        try:
            self._slot(None, lambda: self.req("POST", "/api/generate", {"model": model, "keep_alive": 0}, timeout=30))
        except OSError:
            pass

    def ps(self) -> list[dict]:
        st, d = self.req("GET", "/api/ps", None, timeout=10)
        return (d.get("models") or []) if st == 200 else []

    def chat(self, model: str, messages: list[dict], *, tools=None, num_predict=256, num_ctx=None, think: bool | None = False, cancel=None,
             fmt=None, options: dict | None = None) -> dict:
        # 13-dic: mismas opciones de inferencia que el chat de Lite (num_ctx, hilos, capas y lote según el equipo). Antes el banco no
        # fijaba num_ctx y Ollama cargaba el modelo con su ventana máxima (262 144): ese «hallazgo» lo provocaba la propia prueba.
        opts = {**lite_options(), "temperature": 0, "seed": 7, "num_predict": num_predict, **(options or {})}
        if num_ctx:
            opts["num_ctx"] = num_ctx
        body = {"model": model, "messages": messages, "stream": True, "options": opts}
        if fmt:
            body["format"] = fmt
        if tools:
            body["tools"] = tools
        if think is not None:
            body["think"] = think
        return self._slot(model, lambda: self._stream("/api/chat", body, cancel))

    def _stream(self, path: str, body: dict, cancel) -> dict:
        c = self._conn()
        t0 = time.perf_counter()
        ttft = None
        content, thinking, calls, final = [], [], [], {}
        try:
            c.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
            r = c.getresponse()
            if r.status != 200:
                err = r.read()[:400].decode("utf-8", "replace")
                try:
                    err = json.loads(err).get("error", err)
                except ValueError:
                    pass
                return {"http": r.status, "error": err}
            while True:
                line = r.readline()
                if not line:
                    break
                if cancel is not None and cancel.is_set():
                    return {"http": 499, "error": "cancelado"}
                try:
                    ch = json.loads(line)
                except ValueError:
                    continue
                if ch.get("error"):
                    return {"http": 500, "error": ch["error"]}
                m = ch.get("message") or {}
                if (m.get("content") or m.get("tool_calls")) and ttft is None:
                    ttft = (time.perf_counter() - t0) * 1000
                content.append(m.get("content") or "")
                thinking.append(m.get("thinking") or "")
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    calls.append({"name": fn.get("name"), "arguments": fn.get("arguments")})
                if ch.get("done"):
                    final = ch
                    break
        finally:
            c.close()
        total = (time.perf_counter() - t0) * 1000
        ev, evd = final.get("eval_count") or 0, final.get("eval_duration") or 0
        pe, ped = final.get("prompt_eval_count") or 0, final.get("prompt_eval_duration") or 0
        return {"http": 200, "text": "".join(content), "thinking": "".join(thinking), "calls": calls, "ttft_ms": ttft, "total_ms": total,
                "gen_tokens": ev, "tok_s": (ev / (evd / 1e9)) if evd else None, "prompt_tokens": pe, "prompt_tok_s": (pe / (ped / 1e9)) if ped else None,
                "load_ms": (final.get("load_duration") or 0) / 1e6, "done_reason": final.get("done_reason")}

    def embed(self, model: str, inputs: list[str]) -> dict:
        t0 = time.perf_counter()
        st, d = self.req("POST", "/api/embed", {"model": model, "input": inputs}, timeout=300)
        ms = (time.perf_counter() - t0) * 1000
        if st != 200:
            return {"error": d.get("error") or f"HTTP {st}"}
        return {"vectors": d.get("embeddings") or [], "total_ms": ms, "load_ms": (d.get("load_duration") or 0) / 1e6, "prompt_tokens": d.get("prompt_eval_count")}


def lite_options() -> dict:
    """Opciones que Lite pone en cada petición de chat según el equipo detectado (core/inference_tuning). Vacío fuera de Lite."""
    try:
        from app.providers.inference_tuning import current_hardware, options_from_hardware
        o = options_from_hardware({}, current_hardware())
        return {k: v for k, v in o.items() if k in ("num_ctx", "num_thread", "num_gpu", "num_batch")}
    except Exception:  # noqa: BLE001 — sin hardware registrado (p. ej. tests): opciones por defecto de Ollama
        return {}


def cos(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return sum(x * y for x, y in zip(a, b, strict=False)) / (na * nb)


def is_embedding_model(name: str, details: dict | None) -> bool:
    fam = " ".join([str((details or {}).get("family") or "")] + [str(x) for x in (details or {}).get("families") or []]).lower()
    n = name.lower()
    return any(k in n for k in ("embed", "bge-", "bge:", "e5-", "gte-", "minilm", "mxbai", "nomic-embed", "arctic-embed", "granite-embedding")) or "bert" in fam


class Bench:
    def __init__(self, db: Path, ollama_url, loop=None, lite=None) -> None:
        self.db = Path(db)
        self.lite = lite                                 # callable → LiteChat (canalización real de Lite) o None
        self.loop = loop                                 # bucle de Lite (turno de generación compartido con el chat)
        self.ollama_url = ollama_url                     # callable → URL actual de Ollama según la configuración de Lite
        self._lock = threading.RLock()
        self._thr: threading.Thread | None = None
        self._cancel = threading.Event()
        self.live: dict = {}
        with self._c() as c:
            c.executescript(SCHEMA)
            c.execute("UPDATE runs SET state='INTERRUPTED', ended=? WHERE state IN ('RUNNING','QUEUED')", (time.time(),))

    def _c(self):
        from app.core.db import open_db
        c = open_db(self.db, timeout=10, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    # ── catálogo ──
    def models(self) -> dict:
        ol = OllamaHTTP(self.ollama_url(), loop=self.loop)
        llms, embeds = [], []
        for m in ol.tags():
            name = m.get("name") or m.get("model")
            d = m.get("details") or {}
            item = {"name": name, "size_gb": round((m.get("size") or 0) / 1e9, 1), "params": d.get("parameter_size"), "quant": d.get("quantization_level"),
                    "family": d.get("family")}
            (embeds if is_embedding_model(name, d) else llms).append(item)
        return {"llms": sorted(llms, key=lambda x: x["name"]), "embeds": sorted(embeds, key=lambda x: x["name"]),
                "llm_suites": {k: {"name": v["name"], "why": v["why"], "cases": len(v["cases"])} for k, v in S.LLM_SUITES.items()},
                "embed_suites": {k: {"name": v["name"], "why": v["why"]} for k, v in S.EMBED_SUITES.items()},
                "lite_suites": {k: {"name": v["name"], "why": v["why"], "cases": len(v["cases"]), "auto": bool(v.get("auto"))} for k, v in S.LITE_SUITES.items()},
                "levels": S.LEVELS}

    # ── ejecución ──
    def running(self) -> bool:
        return bool(self._thr and self._thr.is_alive())

    def start(self, cfg: dict) -> dict:
        llms = [x for x in cfg.get("llms") or [] if isinstance(x, str)][:12]
        embeds = [x for x in cfg.get("embeds") or [] if isinstance(x, str)][:12]
        ls = [x for x in cfg.get("llm_suites") or [] if x in S.LLM_SUITES]
        es = [x for x in cfg.get("embed_suites") or [] if x in S.EMBED_SUITES]
        lts = [x for x in cfg.get("lite_suites") or [] if x in S.LITE_SUITES]
        level = cfg.get("level") if cfg.get("level") in S.LEVELS else "quick"
        if lts and not self.lite:
            raise ValueError("las pruebas de Andromeda necesitan la API de Lite y no está disponible")
        if not ((llms and (ls or lts)) or (embeds and es) or any(S.LITE_SUITES[x].get("auto") for x in lts)):
            raise ValueError("elige al menos un modelo y una batería de su tipo")
        installed = {m["name"] for m in OllamaHTTP(self.ollama_url(), loop=self.loop).tags()}
        missing = [m for m in llms + embeds if m not in installed]
        if missing:
            raise ValueError(f"no están descargados en Ollama: {', '.join(missing)}")
        with self._lock:
            if self.running():
                raise ValueError("ya hay una prueba en marcha: espera a que termine o cancélala")
            plan = self._plan(llms, ls, embeds, es, level, lts)
            rid = time.strftime("t%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
            conf = {"llms": llms, "embeds": embeds, "llm_suites": ls, "embed_suites": es, "lite_suites": lts, "level": level}
            with self._c() as c:
                c.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)", (rid, time.time(), None, "RUNNING", json.dumps(conf), 0, len(plan), None))
            self._cancel.clear()
            self.live = {"run_id": rid, "state": "RUNNING", "done": 0, "total": len(plan), "started": time.time(), "model": None, "suite": None, "case": None,
                         "ok": 0, "fail": 0, "errors": 0, "config": conf}
            self._thr = threading.Thread(target=self._loop, args=(rid, plan), daemon=True, name="advdiag-bench")
            self._thr.start()
            return self.get(rid)

    def cancel(self, rid: str) -> None:
        if not self.running() or self.live.get("run_id") != rid:
            raise KeyError(rid)
        self._cancel.set()

    def _plan(self, llms, ls, embeds, es, level, lts=()) -> list[tuple]:
        reps = S.LEVELS[level]["reps"]
        plan = []
        for m in llms:
            for s in ls:
                for case in S.LLM_SUITES[s]["cases"]:
                    if not S.case_in_level(case, level):
                        continue
                    for r in range(1 if (case.get("cold") or case.get("probe_ps")) else reps):
                        plan.append(("llm", m, s, case["id"], r))
            for s in lts:
                if S.LITE_SUITES[s].get("auto"):
                    continue
                for case in S.LITE_SUITES[s]["cases"]:
                    if S.case_in_level(case, level):
                        for r in range(reps):
                            plan.append(("lite", m, s, case["id"], r))
        for s in lts:                                          # enrutador: una vez por prueba, sin forzar modelo
            if S.LITE_SUITES[s].get("auto"):
                for case in S.LITE_SUITES[s]["cases"]:
                    for r in range(reps):
                        plan.append(("lite", "andromeda/auto", s, case["id"], r))
        for m in embeds:
            for s in es:
                for case in S.EMBED_SUITES[s]["cases"]:
                    plan.append(("embed", m, s, case["id"], 0))
        return plan

    def _loop(self, rid: str, plan: list[tuple]) -> None:
        ol = OllamaHTTP(self.ollama_url(), loop=self.loop)
        state, err = "COMPLETED", None
        no_tools: set[str] = set()
        think_mode: dict[str, bool | None] = {}
        prev_model = None
        try:
            for i, (kind, model, suite, cid, rep) in enumerate(plan):
                if self._cancel.is_set():
                    state = "CANCELLED"
                    break
                self.live.update({"model": model, "suite": suite, "case": cid, "kind": kind})
                if prev_model and prev_model != model and not prev_model.startswith("andromeda/"):
                    ol.unload(prev_model)                           # Lite: un solo modelo cargado a la vez
                prev_model = model
                try:
                    if kind == "llm":
                        row = self._llm_trial(ol, model, suite, cid, rep, no_tools, think_mode)
                    elif kind == "lite":
                        row = self._lite_trial(model, suite, cid)
                    else:
                        row = self._embed_trial(ol, model, suite, cid)
                except (OSError, http.client.HTTPException) as e:
                    row = {"ok": None, "error": f"Ollama: {type(e).__name__}: {str(e)[:120]}"}
                self._save(rid, model, kind, suite, cid, rep, row)
                self.live["done"] = i + 1
                self.live["ok" if row.get("ok") else "errors" if row.get("ok") is None else "fail"] += 1
                with self._c() as c:
                    c.execute("UPDATE runs SET done=? WHERE id=?", (i + 1, rid))
        except Exception as e:  # noqa: BLE001 — se guarda el motivo en la prueba en vez de perderlo
            state, err = "FAILED", f"{type(e).__name__}: {e}"[:300]
        with self._c() as c:
            c.execute("UPDATE runs SET state=?, ended=?, error=? WHERE id=?", (state, time.time(), err, rid))
        self.live.update({"state": state, "ended": time.time(), "error": err})

    def _llm_trial(self, ol: OllamaHTTP, model, suite, cid, rep, no_tools, think_mode) -> dict:
        case = next(c for c in S.LLM_SUITES[suite]["cases"] if c["id"] == cid)
        if suite == "tools" and model in no_tools:
            return {"ok": None, "error": "el modelo no admite herramientas"}
        if suite == "code":
            from .sandbox import find_python
            if not find_python():
                return {"ok": None, "error": "no evaluable: no hay Python en el sistema para ejecutar el código"}
        if case.get("cold"):
            ol.unload(model)
        rag_meta = {}
        if case.get("lite_rag"):
            msgs, rag_meta = lite_rag_messages(case["question"])
            rag_meta["rag_expected"] = case.get("expect")
            rag_meta["rag_hit"] = case.get("expect") in rag_meta["rag_retrieved"]
            rag_meta["rag_noise"] = len([d for d in rag_meta["rag_retrieved"] if d != case.get("expect")])
        else:
            msgs = ([{"role": "system", "content": case["system"]}] if case.get("system") else []) + case["messages"]
        think = think_mode.get(model, False)
        if think is not None and "think" in case:                # 15-dic: variante «_think» (multistep): razonamiento activado
            think = bool(case["think"])
        npred = case.get("num_predict", 256)

        def call(m, n, th):
            return ol.chat(model, m, tools=case.get("tools"), num_predict=n, num_ctx=case.get("num_ctx"), think=th, cancel=self._cancel, fmt=case.get("format"))
        res = call(msgs, npred, think)
        if res.get("http") == 400 and "think" in str(res.get("error", "")).lower():
            think_mode[model] = think = None                     # no admite el campo «think»: se repite sin él
            npred *= 4
            res = call(msgs, npred, None)
        fu = case.get("followup")
        if fu and res.get("http") == 200:                        # agente en dos pasos: se devuelve el resultado de la herramienta
            calls = res.get("calls") or []
            if not calls or calls[0].get("name") != fu["tool"]:
                out = {k: res.get(k) for k in ("ttft_ms", "total_ms", "gen_tokens", "tok_s", "prompt_tokens", "prompt_tok_s", "load_ms")}
                out.update({"ok": False, "detail": f"no llamó a {fu['tool']} en el primer paso" + (f" (llamó a {calls[0].get('name')})" if calls else ""),
                            "extra": json.dumps({"answer": (res.get("text") or "")[:400]}, ensure_ascii=False)})
                return out
            first = res
            msgs = msgs + [{"role": "assistant", "content": res.get("text") or "", "tool_calls": [{"function": {"name": calls[0]["name"], "arguments": calls[0].get("arguments") or {}}}]},
                           {"role": "tool", "content": json.dumps(fu["result"], ensure_ascii=False)}]
            res = call(msgs, npred, think)
            if res.get("http") == 200:
                res["ttft_ms"], res["load_ms"] = first.get("ttft_ms"), first.get("load_ms")
                res["total_ms"] = (first.get("total_ms") or 0) + (res.get("total_ms") or 0)
        if case.get("verify") and res.get("http") == 200 and (res.get("text") or "").strip():   # 15-dic: variante «_verify» (multistep)
            from app.providers.multistep import verify_messages
            first = res
            res = call(verify_messages(msgs, first.get("text") or ""), npred, think)
            if res.get("http") == 200:
                res["ttft_ms"], res["load_ms"] = first.get("ttft_ms"), first.get("load_ms")
                res["total_ms"] = (first.get("total_ms") or 0) + (res.get("total_ms") or 0)
                res["gen_tokens"] = (first.get("gen_tokens") or 0) + (res.get("gen_tokens") or 0)
        if res.get("http") != 200:
            e = str(res.get("error"))
            if "does not support tools" in e:
                no_tools.add(model)
                return {"ok": None, "error": "el modelo no admite herramientas"}
            return {"ok": None, "error": e[:200]}
        out = {k: res.get(k) for k in ("ttft_ms", "total_ms", "gen_tokens", "tok_s", "prompt_tokens", "prompt_tok_s", "load_ms")}
        out["think_chars"] = len(res.get("thinking") or "")
        text = res.get("text") or ""
        ex = {"done_reason": res.get("done_reason"), "answer": text[:400], **rag_meta}
        if case.get("probe_ps"):
            for m in ol.ps():
                if m.get("name") == model or m.get("model") == model:
                    ex.update({"case": cid, "num_ctx": case.get("num_ctx"), "context_length": m.get("context_length"),
                               "vram_gb": round((m.get("size_vram") or 0) / 1e9, 2), "size_gb": round((m.get("size") or 0) / 1e9, 2)})
        if case.get("format"):
            ex["format"] = "schema" if isinstance(case["format"], dict) else case["format"]
        if not text.strip() and not res.get("calls") and out["think_chars"]:
            out.update({"ok": False, "detail": f"solo razonó ({out['think_chars']} caracteres) y no llegó a responder (límite de {npred} tokens)",
                        "extra": json.dumps(ex, ensure_ascii=False)})
            return out
        if case.get("check") is None:
            out.update({"ok": True, "detail": f"{res.get('gen_tokens')} tokens", "extra": json.dumps(ex, ensure_ascii=False)})
            return out
        try:
            from .sandbox import NoPython
            ok, detail = case["check"](text, res.get("calls") or [])
        except NoPython as e:
            ok, detail = None, f"no evaluable: {e}"
        out.update({"ok": ok, "detail": detail, "extra": json.dumps(ex, ensure_ascii=False)})
        return out

    def _lite_trial(self, model, suite, cid) -> dict:
        """Andromeda de extremo a extremo: POST /api/chat de Lite en incógnito (sin historial guardado, memoria, web ni MCP)."""
        case = next(c for c in S.LITE_SUITES[suite]["cases"] if c["id"] == cid)
        lc = self.lite() if self.lite else None
        if lc is None:
            return {"ok": None, "error": "la API de Lite no está disponible"}
        res = lc.chat(case["prompt"], model=None if model.startswith("andromeda/") else model, history=case.get("history"), cancel=self._cancel)
        if res.get("http") != 200:
            return {"ok": None, "error": f"Lite: {str(res.get('error'))[:200]}"}
        meta = res.get("meta") or {}
        ctx = meta.get("context") or {}
        text = res.get("text") or ""
        ex = {"answer": text[:400], "model_used": meta.get("model_used"), "power_tier": meta.get("power_tier"), "complexity": meta.get("complexity"),
              "num_ctx": ctx.get("num_ctx"), "input_estimated": ctx.get("input_estimated"), "ttft_real": res.get("ttft_real"),
              "lite_ttft_ms": meta.get("ttft_ms"), "confidence": meta.get("confidence"), "strategy": meta.get("strategy_used")}
        out = {"ttft_ms": res.get("ttft_ms") if res.get("ttft_real") else meta.get("ttft_ms"), "total_ms": res.get("total_ms"),
               "gen_tokens": res.get("gen_tokens"), "prompt_tokens": res.get("prompt_tokens"),
               "tok_s": (res["gen_tokens"] / ((res["total_ms"] - (res.get("ttft_ms") or 0)) / 1000)) if res.get("gen_tokens") and res.get("ttft_real") and res.get("total_ms") and res.get("ttft_ms") and res["total_ms"] > res["ttft_ms"] else None}
        if not text.strip():
            out.update({"ok": False, "detail": "respuesta vacía", "extra": json.dumps(ex, ensure_ascii=False)})
            return out
        if case.get("check") is None:
            d = f"→ {meta.get('model_used') or '?'}" + (f" · gama {meta.get('power_tier')}" if meta.get("power_tier") is not None else "") \
                + (f" · complejidad {meta.get('complexity')}" if meta.get("complexity") is not None else "")
            out.update({"ok": True, "detail": d, "extra": json.dumps(ex, ensure_ascii=False)})
            return out
        ok, detail = case["check"](text, [])
        out.update({"ok": ok, "detail": detail, "extra": json.dumps(ex, ensure_ascii=False)})
        return out

    def _embed_trial(self, ol: OllamaHTTP, model, suite, cid) -> dict:
        if suite == "e_speed":
            if cid == "single":
                ol.unload(model)
                r = ol.embed(model, ["hola"])
                if r.get("error"):
                    return {"ok": None, "error": r["error"]}
                r2 = ol.embed(model, ["¿cómo cambio la contraseña del correo?"])
                dim = len(r2["vectors"][0]) if r2.get("vectors") else None
                return {"ok": True, "load_ms": r["load_ms"], "total_ms": r2.get("total_ms"), "detail": f"dimensión {dim}", "extra": json.dumps({"dim": dim})}
            texts = [t for _, t in S.CORPUS] * 2
            r = ol.embed(model, texts)
            if r.get("error"):
                return {"ok": None, "error": r["error"]}
            per_s = len(texts) / (r["total_ms"] / 1000) if r["total_ms"] else None
            return {"ok": True, "total_ms": r["total_ms"], "tok_s": per_s, "prompt_tokens": r.get("prompt_tokens"), "detail": f"{per_s:.1f} textos/s" if per_s else ""}
        docs = ol.embed(model, [t for _, t in S.CORPUS])
        if docs.get("error"):
            return {"ok": None, "error": docs["error"]}
        dv = docs["vectors"]
        ids = [i for i, _ in S.CORPUS]
        if suite in ("e_retrieval", "e_crosslang"):
            qs = S.QUERIES if suite == "e_retrieval" else [q for q in S.QUERIES if S.lang_of(q[0]) != S.lang_of(dict(S.CORPUS)[q[1]])]
            qv = ol.embed(model, [q for q, _ in qs])
            if qv.get("error"):
                return {"ok": None, "error": qv["error"]}
            r1 = r3 = mrr = 0.0
            misses = []
            for (q, gold), v in zip(qs, qv["vectors"], strict=False):
                rank = sorted(range(len(dv)), key=lambda j: -cos(v, dv[j]))
                pos = [ids[j] for j in rank].index(gold) + 1
                r1 += pos == 1
                r3 += pos <= 3
                mrr += 1 / pos
                if pos > 1:
                    misses.append(f"«{q}» → puesto {pos}")
            n = len(qs) or 1
            m = {"recall1": r1 / n, "recall3": r3 / n, "mrr": mrr / n, "n": len(qs)}
            return {"ok": m["recall1"] >= 0.75, "detail": f"recall@1 {m['recall1']:.0%} · recall@3 {m['recall3']:.0%} · MRR {m['mrr']:.2f}",
                    "extra": json.dumps({**m, "misses": misses[:6]}, ensure_ascii=False)}
        if suite == "e_separation":
            flat = [x for a, b, _ in S.PAIRS for x in (a, b)]
            r = ol.embed(model, flat)
            if r.get("error"):
                return {"ok": None, "error": r["error"]}
            v = r["vectors"]
            sims = [(cos(v[2 * i], v[2 * i + 1]), sim) for i, (_, _, sim) in enumerate(S.PAIRS)]
            pos = [s for s, k in sims if k]
            neg = [s for s, k in sims if not k]
            margin = min(pos) - max(neg)
            thr = (min(pos) + max(neg)) / 2
            return {"ok": margin > 0.05, "detail": f"similares ≥ {min(pos):.2f} · no relacionadas ≤ {max(neg):.2f} · margen {margin:.2f}",
                    "extra": json.dumps({"min_pos": min(pos), "max_neg": max(neg), "margin": margin, "suggested_threshold": round(thr, 3)})}
        if suite == "e_long":
            filler = " ".join([S.CORPUS[k][1] for k in range(len(S.CORPUS)) if k != 8] * 12)
            long_doc = filler + " " + S.CORPUS[8][1]                # el dato relevante al final del documento largo
            r = ol.embed(model, [long_doc, S.CORPUS[8][1], S.QUERIES[8][0]])
            if r.get("error"):
                return {"ok": None, "error": r["error"]}
            v = r["vectors"]
            s_long, s_short = cos(v[2], v[0]), cos(v[2], v[1])
            return {"ok": s_long >= s_short * 0.6, "prompt_tokens": r.get("prompt_tokens"),
                    "detail": f"similitud con el texto corto {s_short:.2f} · dentro de un documento largo {s_long:.2f}",
                    "extra": json.dumps({"short": s_short, "long": s_long, "doc_chars": len(long_doc)})}
        if suite == "e_noise":
            qv = ol.embed(model, [q for q, _ in S.NOISY_QUERIES])
            if qv.get("error"):
                return {"ok": None, "error": qv["error"]}
            r1 = 0
            misses = []
            for (q, gold), v in zip(S.NOISY_QUERIES, qv["vectors"], strict=False):
                top = ids[max(range(len(dv)), key=lambda j: cos(v, dv[j]))]
                r1 += top == gold
                if top != gold:
                    misses.append(f"«{q}» → {top}")
            rate = r1 / len(S.NOISY_QUERIES)
            return {"ok": rate >= 0.75, "detail": f"recall@1 con erratas {rate:.0%}", "extra": json.dumps({"recall1_noisy": rate, "misses": misses[:6]}, ensure_ascii=False)}
        if suite == "e_chunking":
            from app.rag.bm25 import chunk_text
            filler = [t for _, t in S.CORPUS]
            paras = []
            for k, (fact, _) in enumerate(S.CHUNK_FACTS):
                paras += filler[k * 2:(k * 2) + 3] + [fact]
            doc = "\n\n".join(paras)
            res = {}
            for size in (300, 700, 1400):
                chunks = chunk_text(doc, size=size, overlap=min(120, size // 5))
                cv = ol.embed(model, chunks)
                qv = ol.embed(model, [q for _, q in S.CHUNK_FACTS])
                if cv.get("error") or qv.get("error"):
                    return {"ok": None, "error": cv.get("error") or qv.get("error")}
                hit = 0
                for (fact, _), v in zip(S.CHUNK_FACTS, qv["vectors"], strict=False):
                    best = max(range(len(chunks)), key=lambda j: cos(v, cv["vectors"][j]))
                    hit += norm_has(chunks[best], fact)
                res[size] = {"recall1": hit / len(S.CHUNK_FACTS), "chunks": len(chunks)}
            best = max(res, key=lambda k: (res[k]["recall1"], k == 700))
            return {"ok": res[700]["recall1"] >= 0.67, "detail": " · ".join(f"{k} car.: {v['recall1']:.0%}" for k, v in res.items()) + f" → mejor {best}",
                    "extra": json.dumps({"by_size": res, "best_chunk_chars": best, "lite_chunk_chars": 700})}
        return {"ok": None, "error": f"batería desconocida {suite}"}

    def _save(self, rid, model, kind, suite, cid, rep, row) -> None:
        with self._c() as c:
            c.execute("INSERT INTO trials VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (rid, model, kind, suite, cid, rep, None if row.get("ok") is None else int(bool(row["ok"])), row.get("detail"), row.get("ttft_ms"),
                       row.get("total_ms"), row.get("gen_tokens"), row.get("tok_s"), row.get("prompt_tokens"), row.get("prompt_tok_s"), row.get("load_ms"),
                       row.get("think_chars"), row.get("error"), row.get("extra"), time.time()))

    # ── lectura ──
    def list(self, n: int = 30) -> list[dict]:
        with self._c() as c:
            rows = c.execute("SELECT * FROM runs ORDER BY created DESC LIMIT ?", (n,)).fetchall()
        return [{**dict(r), "config": json.loads(r["config"] or "{}")} for r in rows]

    def get(self, rid: str) -> dict | None:
        with self._c() as c:
            r = c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
            if not r:
                return None
            trials = [dict(t) for t in c.execute("SELECT * FROM trials WHERE run_id=? ORDER BY ts", (rid,)).fetchall()]
        out = {**dict(r), "config": json.loads(r["config"] or "{}")}
        if self.live.get("run_id") == rid and out["state"] == "RUNNING":
            out["live"] = {k: self.live.get(k) for k in ("model", "suite", "case", "done", "total", "ok", "fail", "errors", "started")}
        out["summary"] = summarize(trials)
        out["trials"] = [{k: t[k] for k in ("model", "kind", "suite", "case_id", "rep", "ok", "detail", "ttft_ms", "tok_s", "total_ms", "load_ms", "error")} for t in trials[-400:]]
        return out

    def progress(self) -> dict:
        if not self.live:
            return {"running": False}
        lv = dict(self.live)
        lv["running"] = lv.get("state") == "RUNNING"
        if lv["running"] and lv.get("done"):
            el = time.time() - lv["started"]
            lv["eta_s"] = el / lv["done"] * (lv["total"] - lv["done"])
        return lv


RELOAD_MS = 300      # carga del modelo dentro de la petición: otra ventana de contexto (num_ctx) obliga a Ollama a recargarlo


def _warm(t: dict):
    """Primer token sin la recarga del modelo: con otro num_ctx Ollama recarga y ese tiempo no es «leer el contexto». Antes el contexto
    largo salía con 8,9 s de primer token cuando gran parte era la recarga."""
    v, ld = t.get("ttft_ms"), t.get("load_ms") or 0
    if v is None:
        return None
    return max(0.0, v - ld) if ld > RELOAD_MS else v


def _answer(t: dict) -> str:
    try:
        return (json.loads(t.get("extra") or "{}").get("answer") or "")[:300]
    except ValueError:
        return ""


def _per_case(ts: list[dict]) -> list[dict]:
    """Por caso: aciertos y lo medido (modelo y gama del enrutador, ventana y memoria de la calibración de contexto)."""
    by: dict[str, list] = {}
    for t in ts:
        by.setdefault(t["case_id"], []).append(t)
    out = []
    for cid, xs in by.items():
        g = [x for x in xs if x["ok"] is not None]
        e = {}
        for x in xs:
            try:
                d = json.loads(x.get("extra") or "{}")
            except ValueError:
                d = {}
            for k in ("model_used", "power_tier", "complexity", "num_ctx", "context_length", "vram_gb", "size_gb", "rag_retrieved", "rag_expected", "rag_status", "rag_hit", "rag_noise"):
                if d.get(k) is not None:
                    e[k] = d[k]
        out.append({"case": cid, "n": len(xs), "passed": sum(1 for x in g if x["ok"]), "graded": len(g), "ttft_p50": _p50([_warm(x) for x in xs]),
                    "load_p50": _p50([x.get("load_ms") for x in xs]),
                    "total_p50": _p50([x["total_ms"] for x in xs]), **e})
    return out


def norm_has(chunk: str, fact: str) -> bool:
    return S.norm(fact)[:30] in S.norm(chunk)


def lite_rag_messages(question: str) -> tuple[list[dict], dict]:
    """Construye el turno EXACTAMENTE como el chat de Lite: índice BM25 real (troceado de Lite) con documentos de prueba en memoria,
    `prompt_builder.add_documents` y `PromptParts.render()`. No toca el índice del usuario."""
    from app.harness import prompt_builder as pb
    from app.rag.bm25 import BM25Index
    idx = BM25Index(Path("advdiag-rag-memoria.json"), persist=False)       # solo en memoria: nunca toca el disco ni el índice real
    for doc_id, text in S.RAG_DOCS:
        idx.add_document(doc_id, text)
    parts = pb.PromptParts(message=question)
    pb.add_documents(parts, question, idx, incognito=False)
    content = parts.render()
    meta = {"rag_retrieved": parts.meta.get("rag_sources") or [], "rag_status": parts.meta.get("rag_status")}
    return [{"role": "user", "content": content}], meta


def _p50(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def summarize(trials: list[dict]) -> list[dict]:
    """Una fila por modelo y batería: aciertos, no evaluables, errores y medianas de tiempos."""
    groups: dict[tuple, list] = {}
    for t in trials:
        groups.setdefault((t["model"], t["kind"], t["suite"]), []).append(t)
    out = []
    for (model, kind, suite), ts in groups.items():
        graded = [t for t in ts if t["ok"] is not None]
        k = sum(1 for t in graded if t["ok"])
        extra = {}
        for t in ts:
            if t.get("extra"):
                try:
                    e = json.loads(t["extra"])
                    if isinstance(e, dict):
                        extra.update({kk: vv for kk, vv in e.items() if kk != "done_reason"})
                except ValueError:
                    pass
        warm = [t for t in ts if t["case_id"] == "medium"] if suite == "speed" else ts   # primer token con el modelo cargado y prompt corto (sin el prefill de 2 k)
        cold = [t for t in ts if t["suite"] == "speed" and t["case_id"] == "short"]
        out.append({"model": model, "kind": kind, "suite": suite, "n": len(ts), "graded": len(graded), "passed": k,
                    "rate": (k / len(graded)) if graded else None, "errors": sum(1 for t in ts if t["ok"] is None),
                    "error_samples": sorted({t["error"] for t in ts if t["error"]})[:3],
                    "fails": [f"{t['case_id']}: {t['detail']}" for t in ts if t["ok"] == 0][:6],
                    "fail_samples": [{"case": t["case_id"], "detail": t["detail"], "answer": _answer(t)} for t in ts if t["ok"] == 0][:6],
                    "prompt_tokens_p50": _p50([t.get("prompt_tokens") for t in ts]),
                    "cases": _per_case(ts),
                    "ttft_p50": _p50([_warm(t) for t in warm]),
                    "reloads": sum(1 for t in ts if (t.get("load_ms") or 0) > RELOAD_MS and t["case_id"] != "short"), "tok_s_p50": _p50([t["tok_s"] for t in ts]), "total_p50": _p50([t["total_ms"] for t in ts]),
                    "load_ms": _p50([t["load_ms"] for t in cold]) if cold else _p50([t["load_ms"] for t in ts if t["suite"] == "e_speed"]),
                    "prompt_tok_s": _p50([t.get("prompt_tok_s") for t in ts if t["case_id"] == "prefill_2k"]) if suite == "speed" else None,
                    "extra": extra})
    return out
