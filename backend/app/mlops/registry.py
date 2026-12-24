"""
registry.py — Model Registry con flujo de promoción (staging → production), linaje, aprobación y auditoría.

Es la pieza que convierte a Andromeda en un proyecto MLOps de ciclo completo: no basta con tener modelos en Ollama, hay que
VERSIONARLOS, evaluarlos, PROMOVER el mejor a producción y que el sistema SIRVA exactamente esa versión.

Ciclo: registrar versión (score + métricas + digest + huella de código + versión padre) → staging → [solicitud de aprobación →
aprobación] → production. Solo hay UN modelo en «production»; promover otro archiva el anterior.

Estados: none · staging · production · archived
Empresa (ENV-MLOPS-02):
  · LINAJE: `parent_id` (de qué versión sale), `digest` del modelo en Ollama, `code_fingerprint` (huella del código evaluado) y
    `eval_ref` (archivo de resultados de eval/results). `lineage(vid)` recorre la cadena sin caer en ciclos.
  · QUIÉN/CUÁNDO: `created_by`, y un historial `history` (máx. 50 entradas por versión) con cada cambio de estado.
  · APROBACIÓN: política `require_approval` (apagada por defecto = compatible con lo anterior). Si está activa, pasar a
    production exige `approve()` por una persona distinta de quien lo solicitó (cuatro ojos), salvo `self_approve` explícito.
  · REGRESIÓN: `regression_vs_production(vid)` compara con la versión en producción; `regressions()` lista las candidatas peores
    (alimenta /api/alerts). Una promoción que empeora más de `regression_tolerance` se rechaza salvo `force=True` (queda anotado).
Persistencia: SQLite con transacciones (mlops/docstore.py); el JSON de siempre se importa solo la primera vez.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from app.mlops.docstore import DocStore

STAGES = ("none", "staging", "production", "archived")
_MAX_HISTORY = 50
DEFAULT_POLICY = {"require_approval": False, "regression_tolerance": 0.05, "self_approve": True}


class RegistryError(ValueError):
    """Error de negocio con código estable (`code`): la ruta lo traduce a 4xx."""
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _actor(a: str | None) -> str:
    return (str(a or "").strip() or "local")[:60]


def _new_doc() -> dict:
    return {"versions": {}, "policy": dict(DEFAULT_POLICY)}


class ModelRegistry:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._doc = DocStore(self.path, _new_doc)

    # ── Persistencia ─────────────────────────────────────────────────────────
    def _write(self, data: dict) -> None:           # compatibilidad: sustituye el documento
        self._doc.replace(data)

    def _read(self) -> dict:
        d = self._doc.read()
        d.setdefault("versions", {})
        d.setdefault("policy", dict(DEFAULT_POLICY))
        return d

    @staticmethod
    def _norm(data: dict) -> dict:
        data.setdefault("versions", {})
        data.setdefault("policy", dict(DEFAULT_POLICY))
        return data

    @staticmethod
    def _log(entry: dict, event: str, actor: str, **extra) -> None:
        h = entry.setdefault("history", [])
        h.append({"at": _now(), "event": event, "by": actor, **{k: v for k, v in extra.items() if v not in (None, "")}})
        del h[:-_MAX_HISTORY]

    # ── Política ─────────────────────────────────────────────────────────────
    def policy(self) -> dict:
        return {**DEFAULT_POLICY, **self._read()["policy"]}

    def set_policy(self, **cambios) -> dict:
        with self._doc.tx() as data:
            self._norm(data)
            pol = {**DEFAULT_POLICY, **data["policy"]}
            if "require_approval" in cambios:
                pol["require_approval"] = bool(cambios["require_approval"])
            if "self_approve" in cambios:
                pol["self_approve"] = bool(cambios["self_approve"])
            if "regression_tolerance" in cambios:
                try:
                    pol["regression_tolerance"] = min(1.0, max(0.0, float(cambios["regression_tolerance"])))
                except (TypeError, ValueError):
                    raise RegistryError("bad_tolerance", 400) from None
            data["policy"] = pol
            return dict(pol)

    # ── Operaciones ──────────────────────────────────────────────────────────
    def register(self, model: str, version: str = "", eval_score: float | None = None, notes: str = "", *,
                 digest: str = "", parent_id: str = "", metrics: dict | None = None, code_fingerprint: str = "",
                 eval_ref: str = "", actor: str = "") -> dict:
        """Registra una nueva versión de un modelo (estado inicial: staging)."""
        who = _actor(actor)
        with self._doc.tx() as data:
            self._norm(data)
            if parent_id and parent_id not in data["versions"]:
                raise RegistryError("unknown_parent", 404)
            vid = uuid.uuid4().hex[:12]
            entry = {
                "id": vid,
                "model": model.strip(),
                "version": (version or "").strip() or _auto_version(data, model),
                "stage": "staging",
                "eval_score": eval_score,
                "metrics": {str(k)[:60]: v for k, v in list((metrics or {}).items())[:40] if isinstance(v, (int, float))},
                "digest": (digest or "")[:100],
                "code_fingerprint": (code_fingerprint or "")[:64],
                "eval_ref": (eval_ref or "")[:200],
                "parent_id": parent_id or None,
                "notes": (notes or "")[:500],
                "created_at": _now(),
                "created_by": who,
                "promoted_at": None,
                "promoted_by": None,
                "approval": None,
                "history": [],
            }
            self._log(entry, "registered", who, stage="staging")
            data["versions"][vid] = entry
            return entry

    def list(self) -> list[dict]:
        return sorted(self._read()["versions"].values(), key=lambda e: e["created_at"], reverse=True)

    def get(self, vid: str) -> dict | None:
        return self._read()["versions"].get(vid)

    def lineage(self, vid: str) -> list[dict]:
        """Cadena desde `vid` hacia sus antecesores (cada versión una sola vez: tolera ciclos en datos dañados)."""
        vs = self._read()["versions"]
        out, vistos, cur = [], set(), vid
        while cur and cur in vs and cur not in vistos:
            vistos.add(cur)
            e = vs[cur]
            out.append({k: e.get(k) for k in ("id", "model", "version", "stage", "digest", "eval_score", "created_at", "parent_id")})
            cur = e.get("parent_id")
        return out

    # ── Regresión ────────────────────────────────────────────────────────────
    @staticmethod
    def _score(e: dict) -> float | None:
        s = e.get("eval_score")
        return float(s) if isinstance(s, (int, float)) and not isinstance(s, bool) else None

    def regression_vs_production(self, vid: str) -> dict | None:
        data = self._read()
        e = data["versions"].get(vid)
        prod = next((x for x in data["versions"].values() if x["stage"] == "production" and x["id"] != vid), None)
        if e is None or prod is None:
            return None
        a, b = self._score(prod), self._score(e)
        pol = {**DEFAULT_POLICY, **data["policy"]}
        out = {"candidate": vid, "production": prod["id"], "production_score": a, "candidate_score": b,
               "tolerance": pol["regression_tolerance"], "delta": None, "regression": False, "metrics": {}}
        if a is not None and b is not None:
            out["delta"] = round(b - a, 4)
            out["regression"] = (a - b) > pol["regression_tolerance"]
        for k, pv in (prod.get("metrics") or {}).items():
            cv = (e.get("metrics") or {}).get(k)
            if isinstance(cv, (int, float)):
                out["metrics"][k] = {"production": pv, "candidate": cv, "delta": round(cv - pv, 4)}
        return out

    def regressions(self) -> list[dict]:
        """Versiones en staging peores que producción (más allá de la tolerancia): para las alertas."""
        out = []
        for e in self._read()["versions"].values():
            if e["stage"] == "staging":
                r = self.regression_vs_production(e["id"])
                if r and r["regression"]:
                    out.append({**r, "model": e["model"], "version": e["version"]})
        return out

    # ── Promoción y aprobación ───────────────────────────────────────────────
    def request_promotion(self, vid: str, actor: str = "", reason: str = "") -> dict:
        who = _actor(actor)
        with self._doc.tx() as data:
            self._norm(data)
            e = data["versions"].get(vid)
            if not e:
                raise RegistryError("not_found", 404)
            if e["stage"] != "staging":
                raise RegistryError("not_staging", 409)
            e["approval"] = {"state": "pending", "requested_by": who, "requested_at": _now(), "reason": (reason or "")[:300]}
            self._log(e, "approval_requested", who, reason=(reason or "")[:300])
            return e

    def approve(self, vid: str, approver: str = "", approve: bool = True, reason: str = "") -> dict:
        who = _actor(approver)
        with self._doc.tx() as data:
            self._norm(data)
            e = data["versions"].get(vid)
            if not e:
                raise RegistryError("not_found", 404)
            ap = e.get("approval") or {}
            if ap.get("state") != "pending":
                raise RegistryError("no_pending_request", 409)
            pol = {**DEFAULT_POLICY, **data["policy"]}
            if who == ap.get("requested_by") and not pol["self_approve"]:
                raise RegistryError("self_approval_forbidden", 403)
            ap.update({"state": "approved" if approve else "rejected", "decided_by": who, "decided_at": _now(),
                       "decision_reason": (reason or "")[:300]})
            e["approval"] = ap
            self._log(e, "approved" if approve else "rejected", who, reason=(reason or "")[:300])
            return e

    def promote(self, vid: str, stage: str, actor: str = "", *, force: bool = False, reason: str = "") -> dict | None:
        """Cambia el estado. Promover a 'production' archiva la producción actual (solo una a la vez).

        Con política `require_approval` hace falta una aprobación vigente; si empeora a producción más de la tolerancia, se
        rechaza salvo `force=True` (anotado en el historial). Devuelve None si la versión no existe."""
        if stage not in STAGES:
            raise ValueError(f"Estado inválido: {stage}")
        who = _actor(actor)
        with self._doc.tx() as data:
            self._norm(data)
            entry = data["versions"].get(vid)
            if not entry:
                return None
            pol = {**DEFAULT_POLICY, **data["policy"]}
            if stage == "production" and entry["stage"] != "production":
                if pol["require_approval"] and (entry.get("approval") or {}).get("state") != "approved":
                    raise RegistryError("approval_required", 403)
                prod = next((x for x in data["versions"].values() if x["stage"] == "production" and x["id"] != vid), None)
                a, b = (self._score(prod) if prod else None), self._score(entry)
                if a is not None and b is not None and (a - b) > pol["regression_tolerance"] and not force:
                    raise RegistryError("regression_blocked", 409)
                for other in data["versions"].values():
                    if other["id"] != vid and other["stage"] == "production":
                        other["stage"] = "archived"
                        self._log(other, "archived", who, reason=f"sustituida por {vid}")
                entry["promoted_at"] = _now()
                entry["promoted_by"] = who
                if force:
                    self._log(entry, "forced", who, reason=(reason or "regresión aceptada")[:300])
            antes = entry["stage"]
            entry["stage"] = stage
            if antes != stage:
                self._log(entry, "stage", who, **{"from": antes, "to": stage})
            return entry

    def delete(self, vid: str) -> bool:
        with self._doc.tx() as data:
            self._norm(data)
            if vid not in data["versions"]:
                return False
            for e in data["versions"].values():            # los hijos no quedan apuntando a un padre inexistente
                if e.get("parent_id") == vid:
                    e["parent_id"] = None
                    self._log(e, "parent_removed", "local", parent=vid)
            del data["versions"][vid]
            return True

    def production_model(self) -> str | None:
        """Devuelve el TAG del modelo actualmente en producción, o None."""
        e = self.production_entry()
        return e["model"] if e else None

    def production_entry(self) -> dict | None:
        for e in self._read()["versions"].values():
            if e["stage"] == "production":
                return e
        return None

    # ── Informe de auditoría ─────────────────────────────────────────────────
    def audit_report(self) -> dict:
        """Todo lo necesario para una auditoría, con un hash del contenido para detectar manipulación posterior."""
        d = self._read()
        cuerpo = {"policy": {**DEFAULT_POLICY, **d["policy"]}, "versions": sorted(d["versions"].values(), key=lambda e: e["created_at"]),
                  "production": (self.production_entry() or {}).get("id"), "regressions": self.regressions()}
        raw = json.dumps(cuerpo, sort_keys=True, ensure_ascii=False).encode()
        return {**cuerpo, "generated_at": _now(), "sha256": hashlib.sha256(raw).hexdigest()}


def _auto_version(data: dict, model: str) -> str:
    """Genera una etiqueta de versión incremental v1, v2… por modelo."""
    n = sum(1 for e in data["versions"].values() if e["model"] == model.strip())
    return f"v{n + 1}"
