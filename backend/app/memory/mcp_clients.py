"""memory/mcp_clients.py — NEW-32: clientes del servidor MCP de memoria, con token, ámbitos y auditoría.

Cada herramienta externa (editor, otro agente) que consulta la memoria por `andromeda mcp-serve` es un CLIENTE registrado por la
persona: nombre, proyectos que puede ver, si ve también lo global, tope de resultados y si puede PROPONER datos (que quedan
pendientes de aprobación; nunca escribe directamente). El token se enseña UNA vez al crearlo y solo se guarda su SHA-256.
Revocar es inmediato: la siguiente consulta con ese token es 401.

Auditoría (`<datos>/memory_mcp_audit.jsonl`, últimas 5000 líneas): hora, cliente, operación, ámbito, estado NEW-22 y
recuento. Nunca el texto de la consulta (solo su referencia `q_…`) ni el contenido devuelto.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path

FILE = "memory_mcp_clients.json"
AUDIT = "memory_mcp_audit.jsonl"
AUDIT_KEEP = 5000
MAX_CLIENTS = 50
MAX_RESULTS = 20
_PID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_lock = threading.RLock()


def _h(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


class ClientStore:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.path = self.dir / FILE

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        from app.platform_support.fsutil import atomic_write_text
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(items, ensure_ascii=False, indent=1))

    @staticmethod
    def public(c: dict) -> dict:
        return {k: v for k, v in c.items() if k != "token_sha"}

    def create(self, name: str, *, projects: list | None = None, include_global: bool = False, max_results: int = 5,
               can_propose: bool = False) -> tuple[dict, str]:
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise ValueError("name")
        projs = [str(p) for p in (projects or [])]
        if len(projs) > 50 or any(not _PID.match(p) for p in projs):
            raise ValueError("projects")
        if not projs and not include_global:
            raise ValueError("scope")                       # un cliente sin ningún ámbito no tiene sentido
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= MAX_RESULTS:
            raise ValueError("max_results")
        token = secrets.token_urlsafe(32)
        c = {"id": "mc_" + secrets.token_hex(5), "name": name, "projects": sorted(set(projs)), "include_global": bool(include_global),
             "max_results": max_results, "can_propose": bool(can_propose), "created": time.time(), "revoked": None,
             "last_used": None, "token_sha": _h(token)}
        with _lock:
            items = self._load()
            if sum(1 for x in items if not x.get("revoked")) >= MAX_CLIENTS:
                raise ValueError("too_many")
            items.append(c)
            self._save(items)
        return self.public(c), token

    def list(self) -> list[dict]:
        return [self.public(c) for c in self._load()]

    def revoke(self, cid: str) -> bool:
        with _lock:
            items = self._load()
            hit = next((x for x in items if x["id"] == cid and not x.get("revoked")), None)
            if hit is None:
                return False
            hit["revoked"] = time.time()
            self._save(items)
            return True

    def authenticate(self, token: str | None) -> dict | None:
        if not token or len(token) > 200:
            return None
        h = _h(token)
        with _lock:
            items = self._load()
            hit = next((x for x in items if hmac.compare_digest(x.get("token_sha", ""), h)), None)
            if hit is None or hit.get("revoked"):
                return None
            hit["last_used"] = time.time()
            self._save(items)
            return self.public(hit)

    # ── ámbitos ──
    @staticmethod
    def scope_for(client: dict, project: str | None) -> str | None:
        """Ámbito de memoria autorizado para la consulta, o None si el cliente no puede ver lo pedido."""
        if project:
            if project not in client.get("projects", []):
                return None
            return f"project:{project}" if client.get("include_global") else f"only:project:{project}"
        return "global" if client.get("include_global") else None

    # ── auditoría ──
    def audit(self, client_id: str, op: str, scope: str, status: str, count: int = 0, qref: str = "") -> None:
        line = json.dumps({"ts": time.time(), "client": client_id, "op": op, "scope": scope, "status": status, "count": count,
                           "query_ref": qref})
        p = self.dir / AUDIT
        with _lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            try:
                lineas = p.read_text(encoding="utf-8").splitlines()
            except OSError:
                lineas = []
            lineas = (lineas + [line])[-AUDIT_KEEP:]
            from app.platform_support.fsutil import atomic_write_text
            atomic_write_text(p, "\n".join(lineas) + "\n")

    def audit_entries(self, limit: int = 200) -> list[dict]:
        try:
            lineas = (self.dir / AUDIT).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lineas[-limit:]:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out[::-1]
