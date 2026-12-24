"""marketplaces.py — ECO-04: marketplaces de plugins propios del usuario (un `marketplace.json` en una URL https).

Reglas: solo se LEE un JSON (nunca se ejecuta nada del índice), se valida por esquema, se guarda su sha256 y cada plugin
conserva su procedencia (de qué marketplace viene). Un marketplace nunca es «oficial»: `verified` solo es cierto si su URL
coincide EXACTAMENTE con una de VERIFIED_URLS (lista fija en código; no es una firma criptográfica). Instalar sigue pasando
por el flujo de SEC-10 (escáner, procedencia, cuarentena, entra apagado). Formatos admitidos: el de Claude
(`{name, owner, plugins:[{name, source, description, category}]}`) con `source` como ruta relativa `./x` o como
`{source:"url"|"github", url|repo, ref, path}`."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from app.platform_support.fsutil import atomic_write_text

VERIFIED_URLS = frozenset({"https://raw.githubusercontent.com/anthropics/claude-plugins-official/main/.claude-plugin/marketplace.json"})
MAX_PLUGINS = 500
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class MarketplaceError(ValueError):
    pass


def check_url(url: str) -> str:
    u = urlparse(str(url or "").strip())
    if u.scheme != "https" or not u.hostname or u.username or u.password or any(c in str(url) for c in " \n\r\t"):
        raise MarketplaceError("la URL del marketplace debe ser https, sin credenciales")
    return str(url).strip()


def _source(raw, base_url: str) -> dict | None:
    if isinstance(raw, str):
        if not raw.startswith("./") or ".." in raw.split("/"):
            return None
        return {"url": base_url.rsplit("/", 1)[0], "ref": None, "path": raw[2:].strip("/") or None}
    if not isinstance(raw, dict):
        return None
    url = raw.get("url") or (f"https://github.com/{raw['repo']}.git" if re.fullmatch(r"[\w.-]+/[\w.-]+", str(raw.get("repo") or "")) else "")
    if not str(url).startswith("https://") or any(c in str(url) for c in " \n\r\t"):
        return None
    path = raw.get("path")
    if path and (str(path).startswith("/") or ".." in str(path).split("/")):
        return None
    return {"url": str(url), "ref": raw.get("ref") or None, "path": str(path).strip("/") if path else None}


def validate_index(obj, base_url: str) -> tuple[list[dict], list[str]]:
    """→ (entradas válidas normalizadas, errores por entrada). Lanza MarketplaceError si el índice entero no vale."""
    if not isinstance(obj, dict) or not isinstance(obj.get("plugins"), list) or not isinstance(obj.get("name"), str):
        raise MarketplaceError("índice no válido: se espera {name, plugins:[...]}")
    entries, errors = [], []
    for raw in obj["plugins"][:MAX_PLUGINS]:
        pid = str((raw or {}).get("name") or (raw or {}).get("id") or "") if isinstance(raw, dict) else ""
        if not _ID.match(pid):
            errors.append(f"{pid or '?'}: nombre de plugin no válido")
            continue
        src = _source(raw.get("source"), base_url)
        if not src:
            errors.append(f"{pid}: origen no válido (solo https o ruta relativa)")
            continue
        entries.append({"id": pid, "name": str(raw.get("displayName") or pid)[:80], "description": str(raw.get("description") or "")[:400],
                        "category": str(raw.get("category") or "other")[:40], "source": src,
                        "version": str(raw.get("version") or "")[:20] or None})
    return entries, errors


async def default_fetcher(url: str) -> dict:
    from app.core import safe_fetch
    return await safe_fetch.fetch(url)


class MarketplaceStore:
    def __init__(self, directory: Path) -> None:
        self.file = Path(directory) / "marketplaces.json"

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, list) else []
        except Exception:                                       # noqa: BLE001
            return []

    def _save(self, rows: list[dict]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.file, json.dumps(rows, ensure_ascii=False, indent=1))

    def list(self) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "entries"} for r in self._load()]

    def get(self, mid: str) -> dict | None:
        return next((r for r in self._load() if r["id"] == mid), None)

    def entries(self) -> list[dict]:
        out = []
        for r in self._load():
            meta = {"id": r["id"], "name": r["name"], "url": r["url"], "verified": r["verified"]}
            out += [{**e, "marketplace": meta, "official": False, "origin": "marketplace"} for e in r.get("entries") or []]
        return out

    def entry(self, mid: str, pid: str) -> dict | None:
        return next((e for e in self.entries() if e["marketplace"]["id"] == mid and e["id"] == pid), None)

    async def _read(self, url: str, fetcher) -> tuple[dict, list[dict], list[str]]:
        res = await fetcher(url)
        if int(res.get("status") or 0) != 200:
            raise MarketplaceError(f"el marketplace respondió {res.get('status')}")
        body = res["body"]
        try:
            obj = json.loads(body.decode("utf-8"))
        except Exception as e:                                  # noqa: BLE001
            raise MarketplaceError("el marketplace no es JSON válido") from e
        entries, errs = validate_index(obj, url)
        return {"name": obj["name"][:80], "sha256": hashlib.sha256(body).hexdigest()}, entries, errs

    async def add(self, url: str, fetcher=default_fetcher) -> dict:
        url = check_url(url)
        meta, entries, errs = await self._read(url, fetcher)
        mid = hashlib.sha256(url.encode()).hexdigest()[:10]
        rows = [r for r in self._load() if r["id"] != mid]
        row = {"id": mid, "url": url, **meta, "verified": url in VERIFIED_URLS, "official": False, "count": len(entries),
               "skipped": errs[:20], "entries": entries, "added_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "error": None}
        self._save(rows + [row])
        return {k: v for k, v in row.items() if k != "entries"}

    async def refresh(self, mid: str, fetcher=default_fetcher) -> dict:
        rows = self._load()
        row = next((r for r in rows if r["id"] == mid), None)
        if row is None:
            raise MarketplaceError("marketplace desconocido")
        old = row["sha256"]
        try:
            meta, entries, errs = await self._read(row["url"], fetcher)
            row.update(meta, count=len(entries), skipped=errs[:20], entries=entries, error=None)
        except Exception as e:                                  # noqa: BLE001 — se conserva lo anterior
            row["error"] = str(e)[:200]
        row["checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self._save(rows)
        return {**{k: v for k, v in row.items() if k != "entries"}, "changed": row["sha256"] != old}

    def remove(self, mid: str) -> bool:
        rows = self._load()
        keep = [r for r in rows if r["id"] != mid]
        if len(keep) == len(rows):
            return False
        self._save(keep)
        return True
