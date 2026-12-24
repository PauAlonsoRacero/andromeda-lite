"""routes/browser.py — PANE-03 fase 1: comprobación de URL y servidores de desarrollo aprobados para el visor integrado."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.browser import policy

router = APIRouter(prefix="/api/browser", tags=["Browser"])


@router.post("/check")
async def check(request: Request) -> JSONResponse:
    """Body: {"url"}. Responde si el visor puede abrirla y, si no, por qué (clave estable para la interfaz)."""
    url = str((await request.json()).get("url") or "").strip()
    why = await policy.areason(url)         # AUD-016: DNS fuera del event loop
    out = {"allowed": why is None, "reason": why}
    if why is None:
        # UI-B: la CSP de la app (frame-src) solo deja enmarcar loopback → una página pública no se pinta en el iframe: la interfaz
        # lo dice y ofrece abrirla fuera en vez de dejar el visor en blanco. Un servidor local aprobado se sondea una vez.
        out["embed"] = policy.embeddable(url)
        if out["embed"]:
            out.update(await policy.probe_local(url))
        else:
            out["frame"] = "external"
    return JSONResponse(out)


@router.get("/policy")
async def get_policy() -> JSONResponse:
    return JSONResponse({"profile": policy.profile(), "approved": policy.approved()})


@router.post("/approve")
async def approve(request: Request) -> JSONResponse:
    """Aprueba UN servidor de desarrollo local (host:puerto) por sesión. Nunca el de Andromeda."""
    body = await request.json()
    try:
        u = urlsplit(str(body.get("url") or ""))
        host, port = u.hostname or "", u.port or 0
    except ValueError:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_url"})
    if u.scheme not in ("http", "https") or not host or not port or host not in ("localhost", "127.0.0.1", "::1"):
        return JSONResponse(status_code=400, content={"error_key": "browser.approve_local_only"})
    if not policy.approve_dev_server(host, port):
        return JSONResponse(status_code=403, content={"error_key": "browser.approve_denied"})
    return JSONResponse({"approved": policy.approved()})


@router.delete("/approve")
async def revoke(request: Request) -> JSONResponse:
    body = await request.json()
    u = urlsplit(str(body.get("url") or ""))
    if u.hostname and u.port:
        policy.revoke_dev_server(u.hostname, u.port)
    return JSONResponse({"approved": policy.approved()})


# ── NEW-15: cesión del navegador del agente (MCP Playwright) a la persona y vuelta con revalidación ──────────────────────
async def _page_state(request: Request, body: dict) -> dict:
    """Estado de la página: el que envía la interfaz o, si no, `browser_snapshot` del navegador del agente (lectura)."""
    from app.browser import handoff
    if isinstance(body.get("page"), dict):
        return body["page"]
    manager = getattr(request.app.state, "mcp_manager", None)
    sid = next((s for s in ("playwright",) if manager is not None and manager.find_tool(s, "browser_snapshot") is not None), None)
    if sid is None:
        return {}
    try:
        r = await manager.call_tool("browser_snapshot", {}, sid)
        return handoff.page_from_snapshot(r.text if not r.is_error else "")
    except Exception:                                    # noqa: BLE001 — sin navegador: huella vacía (se compara igual)
        return {}


async def _hbody(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        return {}
    return b if isinstance(b, dict) else {}


def _herr(exc) -> JSONResponse:
    return JSONResponse(status_code=409, content={"error": True, "error_key": exc.key})


@router.get("/handoff")
async def handoff_state() -> JSONResponse:
    from app.browser.handoff import HANDOFF
    return JSONResponse(HANDOFF.snapshot())


@router.post("/handoff/{action}")
async def handoff_action(action: str, request: Request) -> JSONResponse:
    """pause {reason?, page?} · take · release {page?} · resume {confirm_changes?} · cancel · reset · clear-unknown {digest}."""
    from app.browser.handoff import HANDOFF, HandoffError
    body = await _hbody(request)
    try:
        if action == "pause":
            return JSONResponse(HANDOFF.pause(await _page_state(request, body), str(body.get("reason") or "")))
        if action == "take":
            return JSONResponse(HANDOFF.take())
        if action == "release":
            return JSONResponse(HANDOFF.release(await _page_state(request, body)))
        if action == "resume":
            return JSONResponse(HANDOFF.resume(confirm_changes=bool(body.get("confirm_changes"))))
        if action == "cancel":
            return JSONResponse(HANDOFF.cancel())
        if action == "reset":
            return JSONResponse(HANDOFF.reset())
        if action == "clear-unknown":
            return JSONResponse({"cleared": HANDOFF.clear_unknown(str(body.get("digest") or ""))})
    except HandoffError as exc:
        return _herr(exc)
    return JSONResponse(status_code=404, content={"error": True, "error_key": "err.not_found"})


# ── NEW-38: navegador delegado con perfil dedicado por sitio ──────────────────────────────────────
@router.get("/delegated")
async def delegated_state() -> JSONResponse:
    from app.browser.delegated import delegated
    return JSONResponse(delegated().public())


@router.post("/delegated/{action}")
async def delegated_action(action: str, request: Request) -> JSONResponse:
    """grant {site, mode: read|act, days?} · revoke {site} (cerrar sesión: borra el perfil) · start {site} · end.
    start/end/revoke desconectan el navegador del agente si estaba en marcha: al volver a usarlo arranca con el perfil que toque."""
    from app.browser.delegated import DelegatedError, delegated
    body = await _hbody(request)
    d = delegated()
    try:
        if action == "grant":
            return JSONResponse(d.grant(str(body.get("site") or ""), str(body.get("mode") or ""), int(body.get("days") or 30)))
        if action not in ("revoke", "start", "end"):
            return JSONResponse(status_code=404, content={"error": True, "error_key": "err.not_found"})
        out = d.revoke(str(body.get("site") or "")) if action == "revoke" else \
            d.start(str(body.get("site") or "")) if action == "start" else d.end()
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={"error": True, "error_key": "err.invalid_request"})
    except DelegatedError as exc:
        return JSONResponse(status_code=400, content={"error": True, "error_key": exc.key})
    manager = getattr(request.app.state, "mcp_manager", None)
    reiniciado = False
    if manager is not None and "playwright" in getattr(manager, "_clients", {}):
        await manager.disconnect_one("playwright")
        reiniciado = True
    return JSONResponse({**out, "browser_restarted": reiniciado})


@router.post("/read")
async def read_public(request: Request) -> JSONResponse:
    """Vista de lectura sin sesión de usuario. Devuelve únicamente texto y enlaces."""
    import asyncio
    from app.core import safe_fetch
    from app.security.netpolicy import OfflineError

    url = str((await request.json()).get("url") or "").strip()
    if await policy.areason(url) or policy.embeddable(url):
        return JSONResponse({"error": "unavailable"}, status_code=403)
    try:
        page = await safe_fetch.fetch(url, allowed_ct=frozenset({"text/html", "text/plain"}),
                                      deadline=10, max_bytes=2_000_000)
        data = await asyncio.to_thread(_reader, page)
    except (safe_fetch.FetchBlocked, OfflineError):
        return JSONResponse({"error": "unavailable"}, status_code=403)
    except Exception:
        return JSONResponse({"error": "unavailable"}, status_code=502)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


def _reader(page: dict) -> dict:
    from html.parser import HTMLParser
    from urllib.parse import urljoin

    class Reader(HTMLParser):
        def __init__(self):
            super().__init__()
            self.skip = 0
            self.title = []
            self.parts = []
            self.links = {}
            self.anchor = ""
            self.heading = False

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "noscript", "svg", "template"):
                self.skip += 1
            if self.skip:
                return
            if tag == "title":
                self.heading = True
            if tag in ("p", "br", "li", "div", "h1", "h2", "h3", "tr", "article"):
                self.parts.append("\n")
            if tag == "a" and len(self.links) < 80:
                try:
                    href = urljoin(page["url"], dict(attrs).get("href") or "")
                    if href.startswith(("https://", "http://")) and len(href) <= 2000:
                        self.anchor = href
                except ValueError:
                    self.anchor = ""

        def handle_endtag(self, tag):
            if tag in ("script", "style", "noscript", "svg", "template"):
                self.skip = max(0, self.skip - 1)
            if tag == "title":
                self.heading = False
            if tag == "a":
                self.anchor = ""

        def handle_data(self, data):
            if self.skip or not data.strip():
                return
            value = " ".join(data.split())
            (self.title if self.heading else self.parts).append(value)
            if self.anchor:
                self.links.setdefault(self.anchor, value[:120])

    raw = page["body"].decode(page.get("encoding") or "utf-8", "replace")
    reader = Reader()
    if page["content_type"] == "text/html":
        reader.feed(raw)
        reader.close()
        raw = "\n\n".join(s.strip() for s in " ".join(reader.parts).splitlines() if s.strip())
    return {"title": " ".join(reader.title)[:200], "text": raw[:100000], "truncated": len(raw) > 100000,
            "links": [{"url": k, "label": v} for k, v in reader.links.items()]}


@router.post("/repositories")
async def repositories(request: Request) -> JSONResponse:
    """Busca metadatos de repositorios públicos bajo petición expresa, sin clonar."""
    import json
    import re
    from urllib.parse import urlencode
    from app.core import safe_fetch

    query = str((await request.json()).get("q") or "").strip()
    if not 1 <= len(query) <= 150:
        return JSONResponse({"error": "query"}, status_code=400)
    url = "https://api.github.com/search/repositories?" + urlencode({"q": query, "per_page": 12})
    try:
        page = await safe_fetch.fetch(url, allowed_ct=frozenset({"application/json"}),
                                      allow_hosts={"api.github.com"}, require_https=True,
                                      max_bytes=500_000, deadline=12)
        items = json.loads(page["body"])["items"]
        rows = [{"name": r["full_name"], "stars": r.get("stargazers_count", 0),
                 "description": str(r.get("description") or "")[:360],
                 "updated": (r.get("pushed_at") or "")[:10],
                 "license": (r.get("license") or {}).get("spdx_id") or "—",
                 "language": r.get("language") or "—"}
                for r in items[:12] if re.fullmatch(r"[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+", r.get("full_name", ""))]
        return JSONResponse({"items": rows}, headers={"Cache-Control": "no-store"})
    except Exception:
        return JSONResponse({"error": "unavailable"}, status_code=502)
