"""skills/workflow_store.py — NEW-25/NEW-52: almacén versionado de workflows y su historial de ejecuciones.

`<datos>/workflows/<id>.json` = {id, versions: [{version, definition, digest, origin, ts, status, validation?, approved_by?}], active}
`<datos>/workflows/runs.jsonl` = una línea por ejecución (entradas incluidas, para poder reejecutar; solo en local).

Estados de una versión: draft → validated → active; retired (otra pasó a activa) y rejected. Guardar una definición distinta crea
SIEMPRE una versión nueva en borrador: editar (a mano o en el editor visual) nunca cambia lo que ya estaba aprobado. Volver a una
versión anterior solo es posible si llegó a aprobarse. Nada se borra.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from app.platform_support import fsutil
from app.skills import workflows as wf

ORIGINS = ("traces", "editor", "text")
MAX_RUNS_KEPT = 2000


class StoreError(Exception):
    def __init__(self, code: str, status: int = 400, detail: str = ""):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail


class WorkflowStore:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir) / "workflows"

    def _path(self, wid: str) -> Path:
        if not wf._ID.match(wid or ""):
            raise StoreError("wf_bad_id", 400)
        return self.dir / f"{wid}.json"

    def _load(self, wid: str) -> dict | None:
        p = self._path(wid)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, rec: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write_json(self._path(rec["id"]), rec, ensure_ascii=False, indent=1)

    # ── lectura ──────────────────────────────────────────────────────────────────
    def get(self, wid: str) -> dict | None:
        return self._load(wid)

    def list(self) -> list[dict]:
        if not self.dir.exists():
            return []
        out = []
        for p in sorted(self.dir.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    @staticmethod
    def version(rec: dict, n: int | None = None) -> dict | None:
        vs = rec.get("versions") or []
        if n is None:
            return vs[-1] if vs else None
        return next((v for v in vs if v["version"] == n), None)

    @staticmethod
    def active(rec: dict) -> dict | None:
        return WorkflowStore.version(rec, rec["active"]) if rec.get("active") else None

    # ── escritura ────────────────────────────────────────────────────────────────
    def save(self, defn: dict, *, origin: str, note: str = "") -> dict:
        """Nueva versión en borrador (si la definición cambió). Devuelve la versión."""
        if origin not in ORIGINS:
            raise StoreError("wf_bad_origin")
        wid = str(defn.get("id") or "")
        with fsutil.locked(self._path(wid)):
            rec = self._load(wid) or {"id": wid, "versions": [], "active": None}
            dg = wf.digest(defn)
            last = self.version(rec)
            if last is not None and last["digest"] == dg and last["status"] in ("draft", "validated"):
                return last
            v = {"version": (last["version"] + 1) if last else 1, "definition": defn, "digest": dg, "origin": origin,
                 "ts": time.time(), "status": "draft", "note": note[:200]}
            rec["versions"].append(v)
            self._save(rec)
            return v

    def set_validation(self, wid: str, n: int, result: dict) -> dict:
        with fsutil.locked(self._path(wid)):
            rec = self._load(wid)
            v = self.version(rec, n) if rec else None
            if v is None:
                raise StoreError("not_found", 404)
            v["validation"] = {**result, "ts": time.time(), "digest": v["digest"]}
            if result.get("ok") and v["status"] == "draft":
                v["status"] = "validated"
            self._save(rec)
            return v

    def approve(self, wid: str, n: int, *, approved_by: str) -> dict:
        """Activa la versión `n` (solo una persona). Exige validación vigente de esa misma huella."""
        if approved_by != "human":
            raise StoreError("wf_human_only", 403)
        with fsutil.locked(self._path(wid)):
            rec = self._load(wid)
            v = self.version(rec, n) if rec else None
            if v is None:
                raise StoreError("not_found", 404)
            if v["status"] not in ("validated", "retired") or (v.get("validation") or {}).get("digest") != v["digest"]:
                raise StoreError("wf_not_validated", 409)
            for o in rec["versions"]:
                if o["status"] == "active":
                    o["status"] = "retired"
            v["status"], v["approved_by"], v["approved_ts"] = "active", approved_by, time.time()
            rec["active"] = n
            self._save(rec)
            return v

    def rollback(self, wid: str, n: int) -> dict:
        """Vuelve a una versión que YA fue aprobada (queda activa; la actual pasa a retirada). No borra nada."""
        rec = self._load(wid)
        v = self.version(rec, n) if rec else None
        if v is None:
            raise StoreError("not_found", 404)
        if not v.get("approved_by"):
            raise StoreError("wf_never_approved", 409)
        return self.approve(wid, n, approved_by="human")

    def reject(self, wid: str, n: int) -> dict:
        with fsutil.locked(self._path(wid)):
            rec = self._load(wid)
            v = self.version(rec, n) if rec else None
            if v is None:
                raise StoreError("not_found", 404)
            if v["status"] == "active":
                raise StoreError("wf_active", 409)
            v["status"] = "rejected"
            self._save(rec)
            return v

    # ── historial de ejecuciones ─────────────────────────────────────────────────
    @property
    def runs_path(self) -> Path:
        return self.dir / "runs.jsonl"

    def record_run(self, wid: str, version: int, inputs: dict, result: dict) -> dict:
        ent = {"run_id": uuid.uuid4().hex[:12], "workflow": wid, "version": version, "digest": result.get("digest"), "ts": time.time(),
               "inputs": inputs, "status": result.get("status"), "metrics": result.get("metrics"),
               "outputs": result.get("outputs") if result.get("status") == "done" else None}
        ck = result.get("checkpoint")                                  # CC-14: solo si quedó a medias (reanudable) y de tamaño razonable
        if ck and result.get("status") not in ("done", "bad_inputs", "invalid") and len(json.dumps(ck, default=str)) <= 200_000:
            ent["checkpoint"] = ck
        self.dir.mkdir(parents=True, exist_ok=True)
        with fsutil.locked(self.runs_path):
            lineas = self.runs_path.read_text(encoding="utf-8").splitlines() if self.runs_path.exists() else []
            lineas.append(json.dumps(ent, ensure_ascii=False, default=str))
            fsutil.atomic_write_text(self.runs_path, "\n".join(lineas[-MAX_RUNS_KEPT:]) + "\n")
        return ent

    def runs(self, wid: str | None = None, limit: int = 100) -> list[dict]:
        if not self.runs_path.exists():
            return []
        out = []
        for ln in self.runs_path.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if wid is None or e.get("workflow") == wid:
                out.append(e)
        return out[-limit:]

    def run(self, wid: str, run_id: str) -> dict | None:
        return next((e for e in reversed(self.runs(wid, MAX_RUNS_KEPT)) if e.get("run_id") == run_id), None)
