"""memory/review.py — NEW-11: propuestas revisables de la revisión periódica de la memoria.

La consolidación en reposo (`consolidation_job`) ya aplica sola las reglas deterministas y deshacibles (duplicados exactos,
caducidad de episodios). Lo que sugiere el MODELO (unificar datos contradictorios) ya no se aplica en silencio: queda aquí como
propuesta con antes/después, motivo y ámbito, y solo se aplica cuando la persona la aprueba.

  · Idempotente: cada propuesta tiene una clave (bloque + antes + después). Una clave ya propuesta, aplicada o rechazada no
    vuelve a entrar: dos disparadores o un reinicio no duplican ni repiten trabajo hecho.
  · Aplicar revisa el bloque en ese momento: si se borró, cambió o se rechazó, la propuesta queda `obsolete` y no se crea
    ningún derivado (un borrado concurrente no resucita nada).
  · Configuración (`<datos>/memory_review.json`): enabled (suspender), every_h (frecuencia, 1–168 h) y notify (contar
    propuestas nuevas sin ver). Sin archivo: activada, cada 6 h, con aviso.
  · Nada de incógnito llega aquí: las conversaciones en incógnito no se guardan ni escriben en la memoria.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

FILE = "memory_review.json"
CONFIG_FILE = "memory_review_config.json"
MAX_ITEMS = 500
MAX_TOMBSTONES = 5000            # PMN-004: claves de propuestas ya resueltas que sobreviven a la poda (política de purga: las más antiguas)
TOMBSTONE_TTL_S = 365 * 86400    # y caducan al año: no se promete idempotencia eterna
MAX_FULL = 8000                  # texto completo (CAS) guardado aparte de la vista previa de 500
DEFAULTS = {"enabled": True, "every_h": 6, "notify": True}
STATUSES = ("proposed", "applied", "rejected", "obsolete")
_lock = threading.RLock()


def _key(ref_id: str, before: str, after: str) -> str:
    return hashlib.sha256(json.dumps([ref_id, before, after], ensure_ascii=False).encode()).hexdigest()[:20]


def _ident(key: str, scope: str) -> str:
    """PMN-004: identidad = ámbito + clave. El store NO entra: lo distingue el uuid de `ref_id` (único por almacén), y
    test_new11 exige que un mismo disparo reentrante con otra etiqueta de store no duplique la propuesta."""
    return hashlib.sha256(json.dumps([scope, key], ensure_ascii=False).encode()).hexdigest()[:24]


def load_config(data_dir: Path | str) -> dict:
    try:
        d = json.loads((Path(data_dir) / CONFIG_FILE).read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    out = dict(DEFAULTS)
    for k in ("enabled", "notify"):                     # PMN-004: validar también al CARGAR (un archivo editado a mano no manda)
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    v = d.get("every_h")
    if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 168:
        out["every_h"] = v
    return out


def save_config(data_dir: Path | str, changes: dict) -> dict:
    cfg = load_config(data_dir)
    for k in ("enabled", "notify"):
        if k in changes:
            if not isinstance(changes[k], bool):
                raise ValueError(k)
            cfg[k] = changes[k]
    if "every_h" in changes:
        v = changes["every_h"]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 168:
            raise ValueError("every_h")
        cfg["every_h"] = v
    from app.platform_support.fsutil import atomic_write_text
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_text(Path(data_dir) / CONFIG_FILE, json.dumps(cfg))
    return cfg


class ReviewStore:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / FILE

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("items"), list):
                return d
        except (OSError, ValueError):
            pass
        return {"items": [], "seen": 0}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_text
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d["v"] = 2
        # lo resuelto más antiguo se poda primero; su identidad pasa a una lápida acotada para que no renazca (PMN-004)
        if len(d["items"]) > MAX_ITEMS:
            vivos = [x for x in d["items"] if x["status"] == "proposed"]
            hechos = [x for x in d["items"] if x["status"] != "proposed"]
            conservar = hechos[-(MAX_ITEMS - len(vivos)):] if len(vivos) < MAX_ITEMS else []
            podados = hechos[:len(hechos) - len(conservar)]
            d["items"] = conservar + (vivos if len(vivos) < MAX_ITEMS else vivos[-MAX_ITEMS:])
            tomb = d.setdefault("tombstones", [])
            tomb.extend({"id": _ident(x["key"], x.get("scope", "global")), "t": x.get("resolved") or x.get("created") or 0,
                         "status": x["status"]} for x in podados)
        tomb = d.get("tombstones")
        if tomb is not None:
            corte = time.time() - TOMBSTONE_TTL_S
            tomb = [t for t in tomb if float(t.get("t") or 0) >= corte]
            d["tombstones"] = tomb[-MAX_TOMBSTONES:]
        atomic_write_text(self.path, json.dumps(d, ensure_ascii=False, indent=1))

    def add_many(self, items: list[dict], *, store_key: str = "") -> list[dict]:
        """Añade las propuestas nuevas (las de clave ya conocida se ignoran). Devuelve las añadidas."""
        nuevas = []
        with _lock:
            d = self._load()
            claves = {_ident(x["key"], x.get("scope", "global")) for x in d["items"]}
            claves |= {t["id"] for t in d.get("tombstones", [])}
            for it in items:
                k = _key(str(it.get("ref_id")), str(it.get("before")), str(it.get("after")))
                scope = str(it.get("scope") or "global")
                ident = _ident(k, scope)
                if ident in claves:
                    continue
                claves.add(ident)
                antes, despues = str(it.get("before")), str(it.get("after"))
                # `before`/`after` son la vista previa (≤500, API intacta); el CAS usa el texto completo y su huella
                p = {"id": "rv_" + k[:12], "key": k, "ref_id": str(it.get("ref_id")), "before": antes[:500],
                     "after": despues[:500], "kind": str(it.get("kind") or ""), "reason": str(it.get("reason") or "")[:200],
                     "scope": scope, "store": store_key[-80:], "created": time.time(),
                     "status": "proposed", "mem_id": None,
                     "before_full": antes[:MAX_FULL], "after_full": despues[:MAX_FULL],
                     "before_sha": hashlib.sha256(antes.encode()).hexdigest()}
                if any(x["id"] == p["id"] for x in d["items"]):      # mismo prefijo de id con otro store/ámbito
                    p["id"] = "rv_" + ident[:12]
                d["items"].append(p)
                nuevas.append(p)
            if nuevas:
                self._save(d)
        return nuevas

    def list(self, status: str | None = None) -> list[dict]:
        return [x for x in self._load()["items"] if status is None or x["status"] == status]

    def get(self, pid: str) -> dict | None:
        return next((x for x in self._load()["items"] if x["id"] == pid), None)

    def set_status(self, pid: str, status: str, **extra) -> dict | None:
        with _lock:
            d = self._load()
            hit = next((x for x in d["items"] if x["id"] == pid), None)
            if hit is None:
                return None
            hit.update(status=status, resolved=time.time(), **extra)
            self._save(d)
            return hit

    def unseen(self) -> int:
        d = self._load()
        return sum(1 for x in d["items"] if x["status"] == "proposed" and x["created"] > float(d.get("seen") or 0))

    def mark_seen(self) -> None:
        with _lock:
            d = self._load()
            d["seen"] = time.time()
            self._save(d)


def apply(store, rs: ReviewStore, pid: str) -> dict:
    """Aplica una propuesta aprobada. Idempotente: aplicar dos veces no crea dos derivados."""
    from app.memory import blocks as mb
    with _lock:
        p = rs.get(pid)
        if p is None:
            raise KeyError(pid)
        if p["status"] != "proposed":
            return p
        antes = p.get("before_full", p["before"])
        if hashlib.sha256(antes.encode()).hexdigest() != p.get("before_sha", hashlib.sha256(antes.encode()).hexdigest()):
            return rs.set_status(pid, "obsolete", mem_id=None)      # propuesta alterada en disco: no se aplica (falla cerrado)
        nid = mb.apply_unified(store, p["ref_id"], antes, p.get("after_full", p["after"]), kind=p["kind"],
                               reason=p["reason"] or "revisión", by="user")
        return rs.set_status(pid, "applied" if nid else "obsolete", mem_id=nid)
