"""artifact_package.py — ART2-019: exportación autocontenida de un artefacto.

1. PAQUETE FIRMADO `.andromeda-artifact` (extiende `share/package`: mismo contenedor, mismos límites, mismo cifrado opcional y misma firma Ed25519):
   `manifest.json` (hash SHA-256 de cada archivo + huella del firmante), `manifest.sig`, `artifact.json` (tipo, título, contenido), `assets/<nombre>`
   y `provenance.json` (productor, revisión, hash del contenido y huella de contenido de la exportación). Un byte alterado → `ShareError`.
2. IMPORTAR = COPIA NO CONFIABLE: se valida el contenido con el `Kind` (se rechaza, no se «arregla»), cada activo contra su hash y su tipo, y se crea
   un artefacto NUEVO (nunca se pisa uno existente, nunca se ejecuta nada). El artefacto importado queda marcado `untrusted` por el propio almacén.
3. HTML AUTOCONTENIDO: una sola página con CSP `default-src 'none'`, sin scripts, sin recursos externos; `assert_self_contained` lo comprueba.
HONESTIDAD: sin `cryptography` el paquete NO se firma (se dice en `signature: unsigned`); la firma prueba integridad y origen de la clave, no que el contenido sea seguro.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from html import escape
from pathlib import Path

from app.artifacts import export_map
from app.artifacts.kinds import ExportError
from app.share import package as pk
from app.security import redact
from app.share.package import ShareError

KIND = "artifact"
MAX_ASSET_FILES = 50
_ASSET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_ASSET_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".csv"}
AVISO = "Contenido de un tercero: se importa como copia NO CONFIABLE (no se ejecuta nada). Revísalo antes de usarlo."


# ── construir ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def build(art: dict, assets: dict[str, bytes], *, key=None, password: str | None = None, producer: str = "", confirm_findings: bool = False,
          project: str = "artifacts") -> bytes:
    """Paquete de UN artefacto. `assets` = {nombre: bytes} ya verificados por quien llama (ver `build_from_store`)."""
    if len(assets) > MAX_ASSET_FILES:
        raise ShareError("demasiados activos")
    for n in assets:
        if not _ASSET.match(n) or Path(n).suffix.lower() not in _ASSET_EXT:
            raise ShareError(f"nombre o tipo de activo no permitido: {n}")
    payload = {"type": art["type"], "title": str(art.get("title") or "")[:300], "revision": int(art.get("revision") or 0), "content": art["content"]}
    body = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
    fnd = redact.find(body.decode("utf-8", "replace"), "artefacto")
    if fnd and not confirm_findings:
        raise ShareError(f"se encontraron {len(fnd)} posibles secretos o datos personales en el artefacto: revísalos y confirma antes de exportar")
    content_sha = hashlib.sha256(json.dumps(art["content"], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    prov = {"producer": producer or "desconocido", "source_id": hashlib.sha256(str(art.get("id", "")).encode()).hexdigest()[:12], "revision": payload["revision"],
            "content_sha256": content_sha, "fingerprint": export_map.fingerprint(art["type"], art["content"]), "app": "Andromeda Lite"}
    blobs: dict[str, bytes] = {"artifact.json": body, "provenance.json": json.dumps(prov, ensure_ascii=False, indent=1).encode("utf-8")}
    for n, d in assets.items():
        blobs[f"assets/{n}"] = d
    man = {"format": pk.FORMAT, "kind": KIND, "app": "Andromeda Lite", "id": uuid.uuid4().hex, "created": int(time.time()), "type": art["type"],
           "files": {n: hashlib.sha256(d).hexdigest() for n, d in sorted(blobs.items())}, "warning": AVISO}
    out = pk.sign_and_zip(man, blobs, key, password)
    pk._egress_guard("artifact.zip", out, {"project_id": project}, blobs, confirmed=confirm_findings)       # noqa: SLF001
    return out


def build_from_store(store, aid: str, **kw) -> bytes:
    """Lee el artefacto y sus activos del almacén; un activo cuyo hash en disco no coincide con el registrado ABORTA (no se empaqueta lo corrupto)."""
    art = store.get(aid)
    assets: dict[str, bytes] = {}
    for a in art.get("assets", []):
        p, _meta, ok = store.asset_verified(aid, a["name"])
        if not ok:
            raise ShareError(f"el activo «{a['name']}» no coincide con su hash registrado: no se exporta")
        assets[a["name"]] = p.read_bytes()
    kw.setdefault("producer", store.producer(aid, art["revision"]))
    return build(art, assets, **kw)


# ── importar (NO CONFIABLE) ─────────────────────────────────────────────────────────────────────────────────────────────────────
def inspect(data: bytes, password: str | None = None, known_fingerprints: set[str] | None = None) -> dict:
    """Valida el paquete sin escribir nada. Rechaza tipo desconocido, contenido que el Kind no acepta y activos inválidos."""
    from app.artifacts import kinds
    c = pk.open_verified(data, password, known_fingerprints, required=("manifest.json", "artifact.json", "provenance.json"),
                         parse=("artifact.json", "provenance.json"), max_files=MAX_ASSET_FILES + 4)
    man, a, prov, z = c["man"], c["docs"]["artifact.json"], c["docs"]["provenance.json"], c["z"]
    if man.get("kind") != KIND:
        raise ShareError("no es un paquete de artefacto")
    if not isinstance(a, dict) or not isinstance(a.get("content"), dict):
        raise ShareError("artifact.json no tiene un contenido válido")
    try:
        kind = kinds.get(str(a.get("type")))
        content = kind.validate(a["content"])
    except ValueError as exc:
        raise ShareError(f"contenido rechazado: {exc}") from exc
    sha = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if isinstance(prov, dict) and prov.get("content_sha256") not in (None, sha):
        raise ShareError("el contenido no coincide con la procedencia declarada")
    assets: dict[str, bytes] = {}
    for n in sorted(c["names"]):
        if not n.startswith("assets/"):
            continue
        name = n[len("assets/"):]
        if not _ASSET.match(name) or Path(name).suffix.lower() not in _ASSET_EXT:
            raise ShareError(f"activo no permitido: {name}")
        assets[name] = z.read(n)
    return {"type": kind.name, "title": str(a.get("title") or "")[:300] or kind.label, "content": content, "assets": assets, "provenance": prov,
            "manifest": {k: man.get(k) for k in ("id", "created", "type", "warning")}, "signature": c["signature"], "fingerprint": c["fingerprint"],
            "known_signer": c["known_signer"], "untrusted": True, "note": AVISO}


def import_into(store, data: bytes, password: str | None = None, known_fingerprints: set[str] | None = None) -> dict:
    """Importa como artefacto NUEVO (copia no confiable). Usa solo la API pública del almacén; nada se ejecuta."""
    imp = inspect(data, password, known_fingerprints)
    art = store.create(imp["type"], imp["title"] + " (importado)", imp["content"], actor="import")
    for n, d in imp["assets"].items():
        store.add_asset(art["id"], n, d)
    return {"artifact": store.get(art["id"]), "signature": imp["signature"], "fingerprint": imp["fingerprint"], "known_signer": imp["known_signer"],
            "provenance": imp["provenance"], "untrusted": True}


# ── HTML autocontenido ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'"
_URL = re.compile(r"url\(\s*['\"]?\s*([^'\")\s]*)", re.I)


def board_html(title: str, svg: str) -> str:
    return ("<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<meta http-equiv=\"Content-Security-Policy\" content=\"{_CSP}\"><title>{escape(title or 'Pizarra')}</title>"
            f"<style>body{{margin:0;background:#fff}}svg{{max-width:100%;height:auto}}</style></head><body>{svg}</body></html>")


def assert_self_contained(data: bytes | str) -> None:
    """ExportError si el HTML puede hacer una petición o ejecutar algo: scripts, marcos, objetos, formularios, <link>, <base>, refresh,
    manejadores on*, `src`/`srcset`/`poster`/`data` no `data:`, `url()`/`@import` no `data:`, o falta la CSP `default-src 'none'`."""
    from lxml import html as lh
    raw = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    root = lh.fromstring(raw)
    problems: set[str] = set()
    csp = [m.get("content", "") for m in root.iter("meta") if str(m.get("http-equiv", "")).lower() == "content-security-policy"]
    if not csp or "default-src 'none'" not in csp[0]:
        problems.add("falta la CSP default-src 'none'")
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag in ("script", "iframe", "frame", "object", "embed", "form", "link", "base", "applet", "audio", "video", "source"):
            problems.add(f"etiqueta <{tag}>")
        if tag == "meta" and str(el.get("http-equiv", "")).lower() == "refresh":
            problems.add("meta refresh")
        for k, v in el.attrib.items():
            kl, vl = k.lower(), str(v).strip().lower()
            if kl.startswith("on"):
                problems.add(f"manejador {kl}")
            elif kl in ("src", "srcset", "poster", "data", "action", "formaction", "background") and not vl.startswith("data:"):
                problems.add(f"{kl} no incrustado")
            elif kl in ("xlink:href",) and not vl.startswith("#"):
                problems.add("xlink:href externo")
            elif kl == "href" and tag != "a" and not vl.startswith(("#", "data:")):
                problems.add(f"href externo en <{tag}>")
            if kl == "style":
                for m in _URL.findall(str(v)):
                    if not m.lower().startswith(("data:", "#")):
                        problems.add("url() externa en style")
        if tag == "style" and (el.text or ""):
            if "@import" in el.text.lower():
                problems.add("@import")
            for m in _URL.findall(el.text):
                if not m.lower().startswith(("data:", "#")):
                    problems.add("url() externa en <style>")
    if problems:
        raise ExportError("el HTML no es autocontenido: " + "; ".join(sorted(problems)[:5]))


def standalone_html(art: dict, directory: Path) -> tuple[bytes, list[str]]:
    """HTML autocontenido de un artefacto (docs, slides, design, whiteboard). Devuelve (bytes, avisos). Otros tipos → ExportError."""
    from app.artifacts import kinds
    from app.artifacts.kinds import design as _d
    from app.artifacts.kinds import docs as _docs
    from app.artifacts.kinds import slides as _s
    t, c, assets, ws = art["type"], art["content"], Path(directory) / "assets", []
    if t == "docs":
        html = _docs.to_html(c, assets, ws)
    elif t == "slides":
        html = _s.to_html(c, assets)
    elif t == "design":
        html = _d.to_html(c)
    elif t == "whiteboard":
        from app.artifacts.kinds import board as _b
        html = board_html(art["title"], _b._svg(c))                         # noqa: SLF001
    else:
        raise ExportError(f"el tipo «{kinds.get(t).label}» no tiene HTML autocontenido")
    data = html.encode("utf-8")
    assert_self_contained(data)
    return data, ws
