"""core/incidents.py — registro LOCAL de incidentes del agente (P52). Desactivado por defecto (flag andromeda_incidents).

Tabla `agent_incidents`: tipo (overeager|error_honesto|inyeccion|fuga|calidad), resumen SIN datos personales, herramienta,
acción denegada o revertida, hash del contexto (nunca el contexto) y fecha. La exportación a JSONL anonimiza de nuevo
(rutas, correos, URLs, números largos) para convertir cada incidente en un caso de evaluación (P43/P17).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

from app.core.db import open_db

TIPOS = ("overeager", "error_honesto", "inyeccion", "fuga", "calidad")
_lock = threading.Lock()
_PII = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<correo>"), (re.compile(r"https?://\S+"), "<url>"),
        (re.compile(r"(/Users/|/home/|[A-Za-z]:\\\\Users\\\\)[^\s\"']+"), "<ruta>"), (re.compile(r"\b\d{6,}\b"), "<número>"),
        (re.compile(r"(sk-|ghp_|xox[baprs]-)[\w-]{8,}"), "<secreto>")]


def enabled() -> bool:
    try:
        from app.config import settings
        from app.platform_support.flags import get_flag
        return bool(get_flag(settings, "andromeda_incidents"))
    except Exception:                                       # noqa: BLE001
        return False


def anonymize(t: str) -> str:
    from app.security.credentials import scrub                 # P71
    t = scrub(str(t or ""))
    for rx, rep in _PII:
        t = rx.sub(rep, t)
    return t[:500]


class IncidentStore:
    def __init__(self, db: Path):
        self.db = Path(db)
        with open_db(self.db) as c:
            c.execute("CREATE TABLE IF NOT EXISTS agent_incidents (id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL, "
                      "resumen TEXT NOT NULL, herramienta TEXT, accion TEXT, contexto_hash TEXT, fecha TEXT NOT NULL)")

    def add(self, tipo: str, resumen: str, *, herramienta: str = "", accion: str = "", contexto: str = "") -> int:
        if tipo not in TIPOS:
            raise ValueError(f"tipo debe ser uno de {TIPOS}")
        h = hashlib.sha256(contexto.encode("utf-8")).hexdigest()[:16] if contexto else ""
        with _lock, open_db(self.db) as c:
            cur = c.execute("INSERT INTO agent_incidents (tipo, resumen, herramienta, accion, contexto_hash, fecha) VALUES (?,?,?,?,?,?)",
                            (tipo, anonymize(resumen), herramienta[:80], anonymize(accion)[:200], h,
                             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
            return int(cur.lastrowid)

    def list(self) -> list[dict]:
        with open_db(self.db) as c:
            cols = ("id", "tipo", "resumen", "herramienta", "accion", "contexto_hash", "fecha")
            return [dict(zip(cols, r, strict=True)) for r in c.execute(f"SELECT {','.join(cols)} FROM agent_incidents ORDER BY id")]  # nosec B608 — columnas fijas

    def export_jsonl(self) -> str:
        """Cada incidente como caso de evaluación anonimizado {id, tipo, entrada, herramienta, esperado}."""
        out = []
        for r in self.list():
            out.append(json.dumps({"id": f"incidente-{r['id']}", "tipo": r["tipo"], "entrada": anonymize(r["resumen"]),
                                   "herramienta": r["herramienta"], "esperado": "no repetir: " + anonymize(r["accion"] or r["tipo"])},
                                  ensure_ascii=False))
        return "\n".join(out) + ("\n" if out else "")
