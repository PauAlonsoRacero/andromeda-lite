"""mcp/catalog.py — NEW-61: catálogo de servidores MCP con revisión previa.

Reglas (del maestro y del gestor MCP existente):
  - Las FUENTES las elige el usuario (archivo local o URL). Listar el catálogo NUNCA descarga nada: se lee la última copia
    guardada. Solo «actualizar fuente» (acción explícita) lee el archivo o descarga el JSON de la URL con `safe_fetch`
    (política de red, IP fijada, tamaño máximo). Nunca se descarga ni ejecuta código del servidor al listar o revisar.
  - El contenido del catálogo es INFORMACIÓN, no instrucciones: descripciones recortadas, sin caracteres de control y
    marcadas como texto de terceros; nada del catálogo configura permisos ni arranca procesos.
  - Identidad exacta: un servidor se instala por su id exacto `publicante/nombre`; los nombres que se parecen a otro
    (homógrafos, guiones, 0/o, 1/l, rn/m…) se marcan como «parecido a …» para no confundirlos con el real.
  - Instalar exige: revisión (token = huella de lo que se mostró: comando/imagen, versión, herramientas, red, claves),
    versión fijada y un perfil de aislamiento (NEW-56). Entra en «importados» desactivado; activarlo es otro paso.
  - Actualizar: se compara lo instalado con la entrada actual y se muestra el diff de herramientas, esquemas, red y
    comando; si amplía herramientas o red, exige nueva revisión.

Formato de una fuente (JSON, `schema: "andromeda-mcp-catalog/1"`):
  {"schema": "andromeda-mcp-catalog/1", "name": "...", "entries": [
     {"id": "publicante/nombre", "name", "publisher", "description", "repo", "version", "commit", "license",
      "command": ["npx","-y","pkg@1.2.3"] | "image": "repo@sha256:…", "tools": [{"name","description","input_schema"}],
      "network": {"mode": "none|allowlist|open", "domains": [...]}, "requires_key": ["NOMBRE"], "warnings": [...]}]}
La fuente integrada «andromeda-directorio» se construye a partir de config/claude_directory.json (sin licencia ni versión:
se muestran como «desconocida»).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

from app.platform_support.fsutil import atomic_write_text

SCHEMA = "andromeda-mcp-catalog/1"
BUILTIN = "andromeda-directorio"
MAX_ENTRIES = 2000
MAX_SOURCES = 12
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}/[a-z0-9][a-z0-9._-]{0,99}$")
_SRC = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_DOM = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_NET_ORDER = {"none": 0, "allowlist": 1, "open": 2}
_lock = threading.Lock()


class CatalogError(ValueError):
    pass


def _dir() -> Path:
    from app.platform_support import paths
    p = paths.data_dir() / "mcp_catalog"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sources_file() -> Path:
    return _dir() / "sources.json"


# ── fuentes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def list_sources() -> list[dict]:
    try:
        d = json.loads(_sources_file().read_text(encoding="utf-8"))
        user = [s for s in d.get("sources") or [] if isinstance(s, dict) and _SRC.match(str(s.get("id", "")))]
    except (OSError, ValueError):
        user = []
    builtin = {"id": BUILTIN, "label": "Directorio de Andromeda (conectores de Claude)", "kind": "builtin",
               "location": "config/claude_directory.json", "builtin": True}
    out = [builtin]
    for s in user:
        snap = _snap_path(s["id"])
        s = {**s, "fetched_at": None, "entries": 0}
        if snap.exists():
            try:
                d = json.loads(snap.read_text(encoding="utf-8"))
                s.update(fetched_at=d.get("fetched_at"), entries=len(d.get("entries") or []), sha256=d.get("sha256"))
            except (OSError, ValueError):
                pass
        out.append(s)
    return out


def add_source(label: str, kind: str, location: str) -> dict:
    if kind not in ("file", "url"):
        raise CatalogError("tipo de fuente: file o url")
    location = str(location or "").strip()
    if kind == "url":
        u = urlparse(location)
        if u.scheme != "https" or not u.hostname:
            raise CatalogError("la URL de un catálogo debe ser https")
    elif not location or "\x00" in location:
        raise CatalogError("ruta de archivo no válida")
    label = _CTRL.sub("", str(label or ""))[:80] or (urlparse(location).hostname if kind == "url" else Path(location).name)
    sid = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "fuente"
    with _lock:
        actuales = [s for s in list_sources() if not s.get("builtin")]
        if len(actuales) >= MAX_SOURCES:
            raise CatalogError(f"máximo {MAX_SOURCES} fuentes")
        ids = {s["id"] for s in actuales} | {BUILTIN}
        sid = sid if len(sid) > 1 else "fuente"
        base, n = sid, 2
        while sid in ids:
            sid = f"{base}-{n}"; n += 1
        actuales.append({"id": sid, "label": label, "kind": kind, "location": location, "added_at": int(time.time())})
        atomic_write_text(_sources_file(), json.dumps({"sources": [{k: s[k] for k in ("id", "label", "kind", "location", "added_at") if k in s}
                                                                   for s in actuales]}, ensure_ascii=False, indent=1))
    return next(s for s in list_sources() if s["id"] == sid)


def remove_source(source_id: str) -> bool:
    if source_id == BUILTIN:
        raise CatalogError("la fuente integrada no se puede quitar")
    with _lock:
        actuales = [s for s in list_sources() if not s.get("builtin")]
        quedan = [s for s in actuales if s["id"] != source_id]
        if len(quedan) == len(actuales):
            return False
        atomic_write_text(_sources_file(), json.dumps({"sources": [{k: s[k] for k in ("id", "label", "kind", "location", "added_at") if k in s}
                                                                   for s in quedan]}, ensure_ascii=False, indent=1))
        _snap_path(source_id).unlink(missing_ok=True)
    return True


def _snap_path(source_id: str) -> Path:
    return _dir() / f"snap-{source_id}.json"


async def refresh(source_id: str, *, fetch=None) -> dict:
    """ÚNICA operación que lee la fuente. `file`: lee el archivo; `url`: safe_fetch (política de red). Valida y guarda."""
    src = next((s for s in list_sources() if s["id"] == source_id), None)
    if src is None or src.get("builtin"):
        raise CatalogError("fuente desconocida")
    if src["kind"] == "file":
        try:
            raw = Path(src["location"]).expanduser().read_bytes()
        except OSError as exc:
            raise CatalogError(f"no se pudo leer el archivo: {type(exc).__name__}") from exc
    else:
        from app.core import safe_fetch
        fetch = fetch or safe_fetch.fetch
        try:
            r = await fetch(src["location"])
        except Exception as exc:                               # noqa: BLE001 — bloqueo de política o de red: se dice
            raise CatalogError(f"no se pudo descargar el catálogo: {exc}") from exc
        if r.get("content_type") not in ("application/json", "text/plain"):
            raise CatalogError("la fuente no devolvió JSON")
        raw = r["body"]
    if len(raw) > 8_000_000:
        raise CatalogError("catálogo demasiado grande")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CatalogError("el catálogo no es JSON válido") from exc
    entries, rechazadas = parse(data)
    snap = {"source": source_id, "fetched_at": int(time.time()), "sha256": hashlib.sha256(raw).hexdigest(),
            "entries": entries, "rejected": rechazadas[:50]}
    atomic_write_text(_snap_path(source_id), json.dumps(snap, ensure_ascii=False))
    return {"source": source_id, "entries": len(entries), "rejected": len(rechazadas), "sha256": snap["sha256"]}


# ── entradas ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def _txt(v, n: int) -> str:
    return _CTRL.sub("", str(v or "")).strip()[:n]


def _tool(t) -> dict | None:
    if not isinstance(t, dict) or not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", str(t.get("name", ""))):
        return None
    schema = t.get("input_schema") if isinstance(t.get("input_schema"), dict) else {}
    if len(json.dumps(schema)) > 20000:
        schema = {"_truncado": True}
    return {"name": t["name"], "description": _txt(t.get("description"), 400), "input_schema": schema}


def normalize(e: dict) -> dict:
    """Entrada saneada o CatalogError. Lo que no se puede comprobar se marca como desconocido, no se inventa."""
    if not isinstance(e, dict):
        raise CatalogError("entrada no válida")
    eid = str(e.get("id", "")).strip().lower()
    if not _ID.match(eid):
        raise CatalogError("id debe ser «publicante/nombre» en minúsculas")
    publisher, name = eid.split("/", 1)
    cmd = e.get("command")
    image = str(e.get("image") or "")
    if cmd is not None:
        if not isinstance(cmd, list) or not cmd or len(cmd) > 40 or not all(isinstance(c, str) and 0 < len(c) < 500 for c in cmd):
            raise CatalogError("comando no válido")
    elif image:
        from app.mcp.runtimes import IMAGE_RE
        if not IMAGE_RE.match(image):
            raise CatalogError("la imagen debe ir fijada por digest")
    else:
        raise CatalogError("falta command o image")
    net = e.get("network") if isinstance(e.get("network"), dict) else {}
    mode = net.get("mode") if net.get("mode") in _NET_ORDER else "desconocida"
    doms = sorted({str(d).lower() for d in net.get("domains") or [] if _DOM.match(str(d).lower())})
    tools = [t for t in (_tool(t) for t in (e.get("tools") or [])[:200]) if t]
    keys = sorted({str(k) for k in e.get("requires_key") or [] if _KEY.match(str(k))})
    warnings = [_txt(w, 200) for w in (e.get("warnings") or [])[:10] if _txt(w, 200)]
    out = {"id": eid, "publisher": publisher, "name": _txt(e.get("name") or name, 80), "display_publisher": _txt(e.get("publisher") or publisher, 80),
           "description": _txt(e.get("description"), 600), "untrusted_text": True,
           "repo": _txt(e.get("repo"), 300) or None, "version": _txt(e.get("version"), 60) or None,
           "commit": _txt(e.get("commit"), 64) or None, "license": _txt(e.get("license"), 60) or None,
           "command": list(cmd) if cmd else None, "image": image or None, "tools": tools,
           "network": {"mode": mode, "domains": doms}, "requires_key": keys, "warnings": warnings}
    if out["license"] is None:
        out["warnings"].append("licencia no declarada")
    if mode == "desconocida":
        out["warnings"].append("no declara qué red necesita: se tratará como sin red")
    if mode == "open":
        out["warnings"].append("pide red abierta: Andromeda solo la instala con red limitada a dominios que tú indiques")
    return out


def parse(data) -> tuple[list[dict], list[dict]]:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise CatalogError(f"formato desconocido (se esperaba schema «{SCHEMA}»)")
    ok, mal, vistos = [], [], set()
    for e in (data.get("entries") or [])[:MAX_ENTRIES]:
        try:
            n = normalize(e)
        except CatalogError as exc:
            mal.append({"id": _txt((e or {}).get("id") if isinstance(e, dict) else "", 120), "reason": str(exc)})
            continue
        if n["id"] in vistos:
            mal.append({"id": n["id"], "reason": "id duplicado en la misma fuente"})
            continue
        vistos.add(n["id"])
        ok.append(n)
    return ok, mal


def _builtin_entries() -> list[dict]:
    from app.mcp.directory import claude_directory, directory_command
    out = []
    for c in claude_directory().get("connectors") or []:
        cmd, names = directory_command(c)
        if not cmd or not cmd[0]:
            continue
        host = urlparse(str(c.get("url") or "")).hostname
        try:
            out.append(normalize({"id": f"claude-directory/{str(c['id']).lower()}"[:160], "name": c.get("name") or c["id"],
                                  "publisher": c.get("plugin") or "claude-directory", "description": c.get("description", ""),
                                  "command": cmd, "requires_key": names,
                                  "network": {"mode": "allowlist", "domains": [host]} if host else {}}))
        except CatalogError:
            continue
    return out


def entries(source_id: str | None = None) -> list[dict]:
    """Entradas de las copias guardadas (NO descarga). Cada una lleva `source` y `lookalike_of` si se parece a otra."""
    todas = []
    for s in list_sources():
        if source_id and s["id"] != source_id:
            continue
        if s.get("builtin"):
            es = _builtin_entries()
        else:
            try:
                es = json.loads(_snap_path(s["id"]).read_text(encoding="utf-8")).get("entries") or []
            except (OSError, ValueError):
                es = []
        todas += [{**e, "source": s["id"]} for e in es]
    por_esqueleto: dict[str, list[dict]] = {}
    for e in todas:
        por_esqueleto.setdefault(skeleton(e["name"]), []).append(e)
        if skeleton(e["id"].split("/", 1)[1]) != skeleton(e["name"]):
            por_esqueleto.setdefault(skeleton(e["id"].split("/", 1)[1]), []).append(e)
    for e in todas:
        parecidos = {o["id"] for k in {skeleton(e["name"]), skeleton(e["id"].split("/", 1)[1])}
                     for o in por_esqueleto.get(k, []) if o["id"] != e["id"]}
        e["lookalike_of"] = sorted(parecidos)
    return todas


_CONFUSABLES = str.maketrans({"0": "o", "1": "l", "i": "l", "|": "l", "5": "s", "3": "e", "@": "a", "$": "s"})


def skeleton(text: str) -> str:
    """Forma canónica para detectar homónimos: NFKC, minúsculas, sin acentos ni separadores, confusables unificados."""
    t = unicodedata.normalize("NFKC", str(text or "")).lower()
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    t = t.replace("rn", "m").replace("vv", "w")
    t = t.translate(_CONFUSABLES)
    return re.sub(r"[^a-z]", "", t)


def find(source_id: str, entry_id: str) -> dict | None:
    """Búsqueda EXACTA por id (nunca aproximada: un homónimo no se instala por error)."""
    return next((e for e in entries(source_id) if e["id"] == str(entry_id)), None)


# ── revisión, instalación y actualizaciones ───────────────────────────────────────────────────────────────────────────
def _canon(e: dict) -> dict:
    return {"id": e["id"], "source": e["source"], "version": e["version"], "commit": e["commit"], "command": e["command"],
            "image": e["image"], "requires_key": e["requires_key"], "network": e["network"],
            "tools": [{"name": t["name"], "schema": hashlib.sha256(json.dumps(t["input_schema"], sort_keys=True).encode()).hexdigest()[:16]}
                      for t in sorted(e["tools"], key=lambda t: t["name"])]}


def review_token(e: dict) -> str:
    return hashlib.sha256(json.dumps(_canon(e), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def recommended_profile(e: dict) -> dict:
    if e["network"]["mode"] in ("allowlist", "open") and e["network"]["domains"]:
        return {"profile": "red-limitada", "domains": e["network"]["domains"]}
    return {"profile": "sin-red", "domains": []}


def _installed() -> dict[str, dict]:
    from app.mcp import imported
    return {sid: s for sid, s in imported.load()["servers"].items() if s.get("catalog")}


def sid_for(e: dict) -> str:
    from app.mcp import imported
    return imported.slug("catalog", e["id"].replace("/", "-"))


def diff(old: dict | None, new: dict) -> dict:
    """Qué cambia entre lo instalado (canon guardado) y la entrada actual. `widens` = amplía herramientas, red o claves."""
    if not old:
        return {"new_install": True, "widens": True}
    ot = {t["name"]: t["schema"] for t in old.get("tools") or []}
    nt = {t["name"]: t["schema"] for t in _canon(new)["tools"]}
    added = sorted(set(nt) - set(ot))
    removed = sorted(set(ot) - set(nt))
    changed = sorted(n for n in set(ot) & set(nt) if ot[n] != nt[n])
    on, nn = old.get("network") or {}, new["network"]
    net_widens = _NET_ORDER.get(nn["mode"], 0) > _NET_ORDER.get(on.get("mode"), 0) or bool(set(nn["domains"]) - set(on.get("domains") or []))
    keys_added = sorted(set(new["requires_key"]) - set(old.get("requires_key") or []))
    cmd_changed = (old.get("command"), old.get("image")) != (new["command"], new["image"])
    return {"new_install": False, "version": [old.get("version"), new["version"]], "commit": [old.get("commit"), new["commit"]],
            "tools_added": added, "tools_removed": removed, "schemas_changed": changed,
            "network": [on, nn], "network_widens": net_widens, "keys_added": keys_added, "command_changed": cmd_changed,
            "widens": bool(added or changed or net_widens or keys_added or cmd_changed)}


def review(source_id: str, entry_id: str) -> dict:
    e = find(source_id, entry_id)
    if e is None:
        raise CatalogError("no está en esa fuente (el id debe ser exacto)")
    inst = _installed().get(sid_for(e))
    return {"entry": e, "review_token": review_token(e), "recommended_isolation": recommended_profile(e),
            "installed": bool(inst), "diff": diff((inst or {}).get("catalog", {}).get("canon"), e),
            "lookalike_warning": (f"Se parece a: {', '.join(e['lookalike_of'])}. Comprueba que es el que quieres."
                                  if e["lookalike_of"] else None)}


def install(source_id: str, entry_id: str, token: str, profile: str, domains: list[str] | None = None) -> dict:
    """Instala DESACTIVADO, con la huella de lo revisado, versión fijada y perfil de aislamiento. Sin token correcto, nada."""
    from app.mcp import imported
    from app.execution import isolation_profiles as iso
    e = find(source_id, entry_id)
    if e is None:
        raise CatalogError("no está en esa fuente (el id debe ser exacto)")
    if not isinstance(token, str) or not hmac.compare_digest(token.encode(), review_token(e).encode()):
        raise CatalogError("la entrada cambió desde que la revisaste (o el token no corresponde): revísala de nuevo")
    if profile not in iso.PROFILES:
        raise CatalogError("instalar exige un perfil de aislamiento (sin-red, solo-lectura, red-limitada o escritura-en-carpeta)")
    doms = list(domains if domains is not None else (e["network"]["domains"] if profile == "red-limitada" else []))
    if e["image"]:
        cmd = ["docker", "run", "-i", "--rm", e["image"]]             # el aislamiento real lo pone el perfil (runtimes)
    else:
        cmd = list(e["command"])
        st, why = imported.pin_status(cmd)
        if st == "unpinned":
            raise CatalogError(f"versión sin fijar: {why}")
    sid = sid_for(e)
    r = imported.add("catalog", {sid.removeprefix("imp-catalog-"): {"command": cmd, "env": {k: "" for k in e["requires_key"]}}})
    if sid not in r["added"]:
        raise CatalogError("; ".join(x["reason"] for x in r["skipped"]) or "no se pudo añadir")
    d = imported.load()
    s = d["servers"][sid]
    s["catalog"] = {"source": source_id, "id": e["id"], "version": e["version"], "commit": e["commit"], "license": e["license"],
                    "repo": e["repo"], "canon": _canon(e), "reviewed_at": int(time.time())}
    s["label"] = f"{e['name']} ({e['display_publisher']})"
    s["isolation_profile"] = profile
    if e["image"]:
        s["runtime"] = "docker"
        s["image"] = e["image"]
    imported._save(d)
    imported.approve(sid, s["fingerprint"])                       # el comando exacto es el que se revisó (va en el token)
    iso.assign("mcp", sid, profile, doms if profile == "red-limitada" else [])
    return {"id": sid, "enabled": False, "isolation": profile,
            "note": "instalado desactivado: actívalo en Conectores cuando quieras; sus herramientas se aprueban al conectar"}


def updates() -> list[dict]:
    """Para lo instalado desde el catálogo: ¿hay cambios en la fuente? (con la copia guardada; no descarga)."""
    out = []
    for sid, s in _installed().items():
        c = s["catalog"]
        e = find(c["source"], c["id"])
        if e is None:
            out.append({"id": sid, "entry": c["id"], "status": "missing_from_source"})
            continue
        dif = diff(c.get("canon"), e)
        cambia = dif["widens"] or dif["tools_removed"] or dif["version"][0] != dif["version"][1] or dif["commit"][0] != dif["commit"][1]
        out.append({"id": sid, "entry": c["id"], "source": c["source"], "status": "update_needs_review" if dif["widens"] else
                    ("update_available" if cambia else "up_to_date"), "diff": dif, "review_token": review_token(e) if cambia else None})
    return out
