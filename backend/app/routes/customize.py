"""routes/customize.py — UX-004: «Descubrir» de Personalizar (skills y plugins).

GET /api/customize/discover?kind=skills|plugins[&context=…&incognito=1]
    → {for_you[≤6], new[≤6], popular[≤6], popular_label, categories[{slug,label,count}]}
GET /api/customize/list?kind=…&section=for-you|new|popular | category=<slug> &q=&sort=name|new&page=1
    → {items, total, page, pages}

Reglas del maestro:
- «Para ti»: las que mejor encajan con el contexto reciente que manda la interfaz (`context`, texto de los últimos mensajes
  locales; el servidor no lo guarda). Sin contexto, o en incógnito, 6 al azar con semilla DIARIA estable (no cambian al
  volver a pedirlas el mismo día). En incógnito nunca se usa el contexto.
- «Nuevas»: por `added_at` descendente. El directorio no trae fechas: sin `added_at`, las skills usan la fecha de su
  carpeta y los plugins el orden inverso del directorio (lo último añadido al final). Es una aproximación, se dice en
  `new_basis`.
- «Más instaladas»: no hay contadores reales de instalaciones → se titula «Destacadas» (`popular_label: "featured"`) con la
  lista curada de `config/customize_featured.json`; nunca se inventan cifras.
"""
from __future__ import annotations

import datetime as _dt
import json
import random
import re
import sys
import unicodedata
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter()

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3]))
FEATURED = ROOT / "config" / "customize_featured.json"
SECCION = 6
PAGINA = 30
KINDS = ("skills", "plugins")


def _norm(t: str) -> list[str]:
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in re.findall(r"[a-z0-9]{3,}", t)]


def _slug(t: str) -> str:
    return "-".join(_norm(t)) or "other"


def _featured() -> dict[str, list[str]]:
    try:
        d = json.loads(FEATURED.read_text(encoding="utf-8"))
        return {k: [str(x) for x in d.get(k) or []] for k in KINDS}
    except Exception:                                          # noqa: BLE001 — sin lista curada: sección vacía
        return {k: [] for k in KINDS}


def _skills(request: Request) -> tuple[list[dict], dict[str, str]]:
    reg = getattr(request.app.state, "skill_registry", None)
    if reg is None:
        raise HTTPException(503, "Skills no disponibles")
    out = []
    for s in reg.list_skills():
        sk = reg.get(s["id"])
        added = 0.0
        try:
            added = Path(sk.path).stat().st_mtime if sk and sk.path else 0.0
        except OSError:
            pass
        cat = (s.get("specialists") or ["other"])[0] or "other"
        meta = getattr(sk, "metadata", {}) or {}
        out.append({"id": s["id"], "name": meta.get("andromeda-display-name") or s["name"], "description": s["description"],
                    "category": _slug(cat), "origin": "plugin" if s.get("plugin") else ("user" if s.get("user_created") else "builtin"),
                    "installed": True, "added_at": meta.get("added_at") or added, "_text": " ".join([s["name"], s["description"], s.get("triggers", "")])})
    labels = {it["category"]: it["category"].replace("-", " ").capitalize() for it in out}
    return out, labels


def _plugins(request: Request) -> tuple[list[dict], dict[str, str]]:
    from app.routes import plugins as pr
    d = pr._directory()
    have = {p["id"] for p in pr._catalog(request)}
    lista = list(d.get("plugins") or [])
    n = len(lista)
    out = []
    for i, p in enumerate(lista):
        out.append({"id": p["id"], "name": p.get("name") or p["id"], "description": p.get("description", ""),
                    "category": p.get("category") or "other", "origin": p.get("marketplace") or p.get("author") or "",
                    "installed": p["id"] in have, "added_at": p.get("added_at") or (i - n),   # sin fecha: orden del directorio
                    "_text": " ".join([p.get("name") or "", p.get("description", "")])})
    labels = dict(d.get("categories") or {})
    return out, labels


def _items(request: Request, kind: str):
    if kind not in KINDS:
        raise HTTPException(422, "kind debe ser skills o plugins")
    return _skills(request) if kind == "skills" else _plugins(request)


def _publico(it: dict) -> dict:
    return {k: v for k, v in it.items() if not k.startswith("_")}


def _por_contexto(items: list[dict], context: str) -> list[dict]:
    q = set(_norm(context))
    if not q:
        return []
    puntos = []
    for it in items:
        n = len(q & set(_norm(it["_text"])))
        if n:
            puntos.append((-n, it["name"].lower(), it))
    return [it for *_, it in sorted(puntos, key=lambda x: (x[0], x[1]))]


def _al_azar_del_dia(items: list[dict], kind: str, hoy: _dt.date | None = None) -> list[dict]:
    hoy = hoy or _dt.date.today()
    orden = sorted(items, key=lambda it: it["id"])
    random.Random(f"{hoy.isoformat()}:{kind}").shuffle(orden)
    return orden


def secciones(items: list[dict], kind: str, *, context: str = "", incognito: bool = False,
              featured: list[str] | None = None, hoy: _dt.date | None = None) -> dict[str, list[dict]]:
    para_ti = [] if incognito else _por_contexto(items, context)
    vistos = {it["id"] for it in para_ti}
    para_ti += [it for it in _al_azar_del_dia(items, kind, hoy) if it["id"] not in vistos]
    nuevas = sorted(items, key=lambda it: (-float(it["added_at"] or 0), it["id"]))
    idx = {it["id"]: it for it in items}
    destacadas = [idx[i] for i in (featured or []) if i in idx]
    return {"for-you": para_ti, "new": nuevas, "popular": destacadas}


def _basis(kind: str) -> str:
    return "folder_mtime" if kind == "skills" else "directory_order"


@router.get("/discover")
async def discover(request: Request, kind: str = "skills", context: str = "", incognito: bool = False) -> JSONResponse:
    items, labels = _items(request, kind)
    s = secciones(items, kind, context=context[:4000], incognito=incognito, featured=_featured()[kind])
    cuenta: dict[str, int] = {}
    for it in items:
        cuenta[it["category"]] = cuenta.get(it["category"], 0) + 1
    cats = [{"slug": c, "label": labels.get(c, c), "count": n} for c, n in sorted(cuenta.items(), key=lambda x: labels.get(x[0], x[0]).lower())]
    return JSONResponse({"kind": kind,
                         "for_you": [_publico(x) for x in s["for-you"][:SECCION]],
                         "new": [_publico(x) for x in s["new"][:SECCION]],
                         "popular": [_publico(x) for x in s["popular"][:SECCION]],
                         "popular_label": "featured", "new_basis": _basis(kind),
                         "categories": cats})


@router.get("/list")
async def listing(request: Request, kind: str = "skills", section: str = "", category: str = "", q: str = "",
                  sort: str = "name", page: int = 1, context: str = "", incognito: bool = False) -> JSONResponse:
    items, labels = _items(request, kind)
    if section:
        if section not in ("for-you", "new", "popular"):
            raise HTTPException(422, "section desconocida")
        items = secciones(items, kind, context=context[:4000], incognito=incognito, featured=_featured()[kind])[section]
    if category:
        items = [it for it in items if it["category"] == category]
    if q.strip():
        t = set(_norm(q))
        items = [it for it in items if t <= set(_norm(it["_text"] + " " + it["name"]))]
    if sort == "new":
        items = sorted(items, key=lambda it: (-float(it["added_at"] or 0), it["id"]))
    elif sort == "name" and not section:
        items = sorted(items, key=lambda it: it["name"].lower())
    elif sort not in ("name", "new"):
        raise HTTPException(422, "sort debe ser name o new")
    total = len(items)
    pages = max(1, -(-total // PAGINA))
    page = min(max(1, int(page)), pages)
    trozo = items[(page - 1) * PAGINA: page * PAGINA]
    return JSONResponse({"kind": kind, "items": [_publico(x) for x in trozo], "total": total, "page": page, "pages": pages,
                         "category_label": labels.get(category, category) if category else ""})


# ── NEW-64: búsqueda unificada de skills, plugins y servidores MCP (instalados y disponibles) ─────────────────────────────
TIPOS = ("skill", "plugin", "mcp")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def _texto_tercero(t: str, n: int = 300) -> str:
    """Descripción de terceros: se muestra recortada y sin caracteres invisibles; NUNCA puntúa en el orden."""
    return _CTRL.sub("", str(t or "")).strip()[:n]


def _firma_skill(sk) -> str:
    """Estado de firma (NEW-60) de una skill instalada: verified/integrity_only/unsigned/invalid/revoked/… o unknown."""
    try:
        from app.platform_support import paths
        from app.skills import integrity
        carpeta = Path(sk.path)
        carpeta = carpeta if carpeta.is_dir() else carpeta.parent
        man, err = integrity.read_manifest_from_folder(carpeta)
        if err:
            return "invalid"
        return integrity.verify(man, integrity.folder_hashes(carpeta), integrity.TrustStore(paths.data_dir()))["status"]
    except Exception:                                          # noqa: BLE001 — sin módulo de firmas o sin carpeta: no se inventa
        return "unknown"


def _indice(request: Request) -> list[dict]:
    """Índice local: SOLO lee lo que ya está en el equipo (registro, directorio local, copias guardadas del catálogo MCP).
    Ver un resultado no descarga nada."""
    out: list[dict] = []
    reg = getattr(request.app.state, "skill_registry", None)
    if reg is not None:
        for s in reg.list_skills():
            sk = reg.get(s["id"])
            meta = getattr(sk, "metadata", {}) or {}
            origen = "plugin" if s.get("plugin") else ("user" if s.get("user_created") else "builtin")
            herramientas = [t for t in str(meta.get("allowed-tools") or "").replace(",", " ").split() if t]
            out.append({"type": "skill", "id": s["id"], "name": meta.get("andromeda-display-name") or s["name"],
                        "description": _texto_tercero(s.get("description")), "origin": origen, "installed": True,
                        "version": meta.get("version"), "permissions": {"tools": herramientas or None,
                                                                        "network": meta.get("andromeda-network") or "desconocida"},
                        "signature": _firma_skill(sk) if sk else "unknown", "_rank": " ".join([s["name"], s["id"]])})
    try:
        from app.routes import plugins as pr
        have = {p["id"]: p for p in pr._catalog(request)}
        for p in pr._directory().get("plugins") or []:
            inst = p["id"] in have
            out.append({"type": "plugin", "id": p["id"], "name": p.get("name") or p["id"],
                        "description": _texto_tercero(p.get("description")),
                        "origin": f"marketplace:{p.get('marketplace') or p.get('author') or 'directorio'}", "installed": inst,
                        "version": p.get("version"), "permissions": {"tools": None, "network": "desconocida"},
                        "signature": "unknown", "_rank": " ".join([p.get("name") or "", p["id"]]),
                        "untrusted_text": True,
                        # Instalar = POST /api/plugins/install (escáner SEC-10 + cuarentena; entra apagado). La verificación de
                        # firma de NEW-60 la añade ese flujo (área de skills/paquetes): aquí solo se enlaza, no se instala.
                        "install": None if inst else {"endpoint": "/api/plugins/install", "method": "POST", "body": {"id": p["id"]},
                                                      "flow": "revisión del plugin (escáner, cuarentena y firma)"}})
        for pid, p in have.items():
            if not any(x["type"] == "plugin" and x["id"] == pid for x in out):
                out.append({"type": "plugin", "id": pid, "name": p.get("name") or pid, "description": _texto_tercero(p.get("description")),
                            "origin": "local", "installed": True, "version": p.get("version"),
                            "permissions": {"tools": None, "network": "desconocida"}, "signature": "unknown",
                            "_rank": " ".join([p.get("name") or "", pid])})
    except Exception:                                          # noqa: BLE001 — sin plugins: el resto del índice sigue
        pass
    from app.control_plane import mcp_catalog as catalog
    from app.mcp import imported
    instalados_mcp: set[str] = set()
    for sid, s in imported.load()["servers"].items():
        c = s.get("catalog") or {}
        instalados_mcp.add(c.get("id") or sid)
        out.append({"type": "mcp", "id": sid, "name": s.get("label") or sid, "description": "",
                    "origin": f"catalog:{c['source']}" if c else f"importado:{s.get('source')}", "installed": True,
                    "version": c.get("version"), "permissions": {"keys": s.get("requires_key") or [],
                                                                 "isolation": s.get("isolation_profile") or "nativo"},
                    "signature": "unknown", "_rank": " ".join([s.get("label") or "", sid, c.get("id") or ""])})
    for e in catalog.entries():
        if e["id"] in instalados_mcp:
            continue
        out.append({"type": "mcp", "id": e["id"], "name": e["name"], "description": _texto_tercero(e["description"]),
                    "origin": f"catalog:{e['source']}", "installed": False, "version": e["version"],
                    "permissions": {"network": e["network"]["mode"], "domains": e["network"]["domains"],
                                    "keys": e["requires_key"], "tools": [t["name"] for t in e["tools"]]},
                    "license": e["license"], "lookalike_of": e["lookalike_of"], "signature": "unknown",
                    "untrusted_text": True,
                    # nombre, id y nombres de herramientas declaradas (identificadores, no prosa): la descripción no puntúa
                    "_rank": " ".join([e["name"], e["id"], *(t["name"].replace("_", " ") for t in e["tools"])]),
                    "install": {"review": "/api/mcp/catalog/review", "source": e["source"], "id": e["id"],
                                "flow": "revisión con permisos a la vista y perfil de aislamiento"}})
    return out


def _puntua(it: dict, terms: list[str]) -> int:
    """Solo nombre e id (y su forma normalizada): el texto de terceros no puede subir un resultado."""
    campo = set(_norm(it["_rank"]))
    if not terms:
        return 1
    hits = sum(1 for t in terms if t in campo or any(w.startswith(t) for w in campo))
    return hits if hits == len(terms) else 0


@router.get("/search")
async def unified_search(request: Request, q: str = "", type: str = "", perm: str = "", origin: str = "",
                         limit: int = 50) -> JSONResponse:
    """GET /api/customize/search?q=&type=skill|plugin|mcp&perm=network:none|network:open|keys|tools&origin=builtin|user|catalog…
    → {installed: [...], available: [...]} — lo instalado primero y aparte. Ver no descarga nada."""
    if type and type not in TIPOS:
        raise HTTPException(422, "type debe ser skill, plugin o mcp")
    terms = _norm(q)
    items = _indice(request)
    if type:
        items = [it for it in items if it["type"] == type]
    if origin:
        items = [it for it in items if str(it["origin"]).startswith(origin)]
    if perm:
        k, _, v = perm.partition(":")
        if k not in ("network", "keys", "tools", "isolation"):
            raise HTTPException(422, "perm desconocido: network:<modo> | keys | tools | isolation:<perfil>")

        def ok(it):
            p = it.get("permissions") or {}
            if k == "network":
                return str(p.get("network")) == v
            if k == "keys":
                return bool(p.get("keys"))
            if k == "tools":
                return bool(p.get("tools"))
            if k == "isolation":
                return str(p.get("isolation")) == v
            raise HTTPException(422, "perm desconocido: network:<modo> | keys | tools | isolation:<perfil>")
        items = [it for it in items if ok(it)]
    puntuados = [(_puntua(it, terms), it) for it in items]
    puntuados = [x for x in puntuados if x[0] > 0]
    puntuados.sort(key=lambda x: (-x[0], x[1]["name"].lower(), x[1]["id"]))
    limit = max(1, min(int(limit), 200))
    inst = [_publico(it) for s, it in puntuados if it["installed"]][:limit]
    disp = [_publico(it) for s, it in puntuados if not it["installed"]][:limit]
    return JSONResponse({"query": q, "installed": inst, "available": disp,
                         "note": "Los resultados disponibles no se descargan al buscar; instalar pasa por revisión."})
