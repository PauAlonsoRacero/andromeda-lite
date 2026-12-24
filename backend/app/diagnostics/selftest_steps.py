"""selftest_steps.py — los escenarios de la «Prueba». Cada uno devuelve un dict con métricas (o lanza Skip)."""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx

from app.diagnostics.selftest import FAIL, OK, SKIP, TAG, WARN, Cancelled, Run, Skip

_ES = set("el la los las de que y en un una es por con para se del al lo como más pero sus le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos durante todos uno les ni contra otros ese eso ante ellos e esto mí antes algunos qué unos yo otro otras otra él tanto esa estos mucho quienes nada muchos cual poco ella estar estas algunas algo nosotros".split())
_EN = set("the and of to is in that for with you it as are on this be by at or from have an not but they his her was we can if your which their has will one all would there about what when more so up out into than them some could other these its only then how also any new".split())
_WORD = re.compile(r"[a-záéíóúüñ]+", re.I)
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_SKIP_SWEEP = ("/selftest", "/openapi", "/docs", "/redoc", "/api/diagnostics/events", "/api/diagnostics/export", "/api/diagnostics/snapshot",
               "/api/system/open-url", "shutdown", "restart", "quit", "logout", "/stream", "/sse")


def idioma(texto: str) -> str:
    w = [x.lower() for x in _WORD.findall(texto or "")]
    es, en = sum(x in _ES for x in w), sum(x in _EN for x in w)
    if es + en < 3:
        return "?"
    return "es" if es >= en else "en"


class Ctx:
    def __init__(self, run: Run, client: httpx.AsyncClient, base: str):
        self.run, self.c, self.base = run, client, base.rstrip("/")
        self.llms: list[dict] = []
        self.embeds: list[dict] = []
        self.ollama_ok = False
        self.active: str | None = None
        self.search_ok = True

    async def ollama(self, method: str, path: str, **kw) -> httpx.Response:
        async with httpx.AsyncClient(trust_env=False, timeout=kw.pop("timeout", 300)) as c:
            return await c.request(method, f"{self.base}{path}", **kw)

    async def chat(self, prompt: str, **extra) -> dict:
        """POST /api/chat en streaming. Devuelve texto, TTFT, nº de trozos y metadatos finales."""
        body = {"prompt": prompt, "stream": True, "incognito": True, "web_search": False, **extra}
        t0 = time.perf_counter()
        ttft, text, chunks, meta, err, models = None, "", 0, {}, None, set()
        async with self.c.stream("POST", "/api/chat", json=body, timeout=None) as r:
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {(await r.aread()).decode('utf-8', 'replace')[:200]}")
            async for ln in r.aiter_lines():
                if not ln.startswith("data: "):
                    continue
                d = ln[6:].strip()
                if d == "[DONE]":
                    break
                try:
                    ch = json.loads(d)
                except ValueError:
                    continue
                m = ch.get("metadata") or {}
                if ch.get("is_final"):
                    meta = m
                    if m.get("model_used"):
                        models.add(m["model_used"])
                    if m.get("error"):
                        err = ch.get("content") or "error"
                elif ch.get("content") and not m.get("phase") and not m.get("placeholder"):
                    if ttft is None:
                        ttft = round((time.perf_counter() - t0) * 1000)
                    text += ch["content"]
                    chunks += 1
                    if ch.get("model"):
                        models.add(ch["model"])
        return {"text": text, "ttft_ms": ttft, "chunks": chunks, "total_ms": round((time.perf_counter() - t0) * 1000), "meta": meta,
                "error": err, "models": sorted(models)}


# ── Sistema ────────────────────────────────────────────────────────────────────────────────────────
async def sistema(x: Ctx) -> None:
    run = x.run

    async def ollama():
        try:
            v = (await x.ollama("GET", "/api/version", timeout=6)).json().get("version")
            tags = (await x.ollama("GET", "/api/tags", timeout=8)).json().get("models", [])
        except Exception as e:                                       # noqa: BLE001
            x.ollama_ok = False
            raise RuntimeError(f"Ollama no responde en {x.base}: {type(e).__name__}") from e
        from app.providers import single_model as sm
        x.ollama_ok = True
        x.llms = sorted([m for m in tags if not sm.is_embedding(m["name"])], key=lambda m: m.get("size", 0))
        x.embeds = [m for m in tags if sm.is_embedding(m["name"])]
        x.active = sm.get_active()
        return {"ollama_version": v, "llms": [{"n": m["name"], "gb": round(m.get("size", 0) / 1e9, 2), "quant": (m.get("details") or {}).get("quantization_level"),
                                               "params": (m.get("details") or {}).get("parameter_size")} for m in x.llms],
                "embeddings": [m["name"] for m in x.embeds], "activo": x.active,
                "detail": f"Ollama {v} · {len(x.llms)} LLM · {len(x.embeds)} embeddings"}
    await run.step("Sistema", "Ollama y modelos instalados", ollama, timeout=15)

    async def ps():
        if not x.ollama_ok:
            raise Skip("Ollama apagado")
        from app.providers import single_model as sm
        cur = await sm.loaded(x.base)
        st = OK
        if len(cur["llms"]) > 1 and sm.enabled():
            st = WARN
        return {"status": st, "cargados": cur, "detail": f"{len(cur['llms'])} LLM y {len(cur['embeddings'])} embeddings cargados" +
                (" — Lite debería tener solo 1 LLM" if st == WARN else "")}
    await run.step("Sistema", "Modelos cargados ahora (/api/ps)", ps, timeout=15)

    async def ui():
        r = await x.c.get("/")
        if r.status_code != 200:
            raise RuntimeError(f"/ devolvió HTTP {r.status_code} (¿falta frontend/dist?)")
        assets = sorted(set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', r.text)))
        bad = []
        for a in assets[:40]:
            rr = await x.c.get(a)
            if rr.status_code != 200:
                bad.append(f"{a}: {rr.status_code}")
        return {"status": FAIL if bad else OK, "assets": len(assets), "fallan": bad, "detail": f"{len(assets)} recursos de la interfaz" + (f"; fallan {bad}" if bad else "")}
    await run.step("Sistema", "Interfaz servida (index + assets)", ui, timeout=60)


# ── Barrido de rutas GET ───────────────────────────────────────────────────────────────────────────
async def barrido(x: Ctx) -> None:
    try:
        paths = x.run.app.openapi().get("paths", {})        # FastAPI recientes anidan los routers: el esquema los trae ya aplanados
    except Exception:                                        # noqa: BLE001
        paths = {}
    rutas = sorted(p for p, m in paths.items() if "get" in m and "{" not in p and not any(s in p for s in _SKIP_SWEEP))
    x.run.total_est += len(rutas)
    for path in rutas:
        async def un(path=path):
            t = time.perf_counter()
            n, ctype = 0, ""
            async with x.c.stream("GET", path, timeout=20) as r:
                ctype = r.headers.get("content-type", "")
                if "event-stream" not in ctype:
                    async for ch in r.aiter_bytes():
                        n += len(ch)
                        if n > 262_144:
                            break
                code = r.status_code
            ms = round((time.perf_counter() - t) * 1000)
            if code == 422:
                raise Skip("necesita parámetros")
            st = OK
            if code >= 500 and code != 503:
                st = FAIL
            elif code in (401, 403, 404, 405, 501, 503):
                st = WARN
            elif ms > 1500:
                st = WARN
            return {"status": st, "http": code, "bytes": n, "ctype": ctype.split(";")[0], "detail": f"HTTP {code} · {n} B" + (" · lenta" if ms > 1500 else "")}
        await x.run.step("Barrido GET", path, un, timeout=25)
