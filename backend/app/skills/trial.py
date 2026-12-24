"""skills/trial.py — NEW-26: graduar y podar lo aprendido (propuesta → evaluación → prueba → promoción, retirada o caducidad).

Ciclo único para lo que proponen NEW-01 (skills desde ejecuciones), NEW-20 (reparaciones) y NEW-63 (sesión de aprendizaje):
  1. **Propuesta**: se guarda con su evaluación mecánica (`evaluate`). Nada se escribe en las skills.
  2. **Aprobación** (`approve`, `approved is True` desde la interfaz): una propuesta que no pasa la evaluación NO se guarda nunca.
     Al aprobarla la skill se escribe con el registro de versiones existente (`SkillRegistry.save_user_skill`, que guarda la
     versión anterior) y entra **a prueba**.
  3. **Prueba**: los usos se cuentan desde las trazas (`skill_load` dentro de una ejecución): bien = la ejecución terminó sin
     pasos con error; mal = error o pasos fallidos. Las correcciones del usuario (`feedback`) pesan CORRECTION_WEIGHT.
  4. **Barrido** (`sweep`): con ≥ RETIRE_FAIL de peso en fallos y más fallos que aciertos se retira; sin usos en TRIAL_DAYS caduca
     (en ambos casos se vuelve a la versión aprobada anterior o se quita la skill nueva; queda en el historial y se puede
     restaurar); con ≥ PROMOTE_OK de peso en aciertos queda **lista para promover**, y promover exige otra aprobación.
Retirar o caducar no aplica nada nuevo: solo deshace lo que estaba a prueba. Todo queda en `<datos>/skill_learning.json`.

NEW-113/114 (mismo ciclo, sin otro almacén):
  · Toda propuesta cita evidencia (sesión/ejecución/paso) o se descarta; crear exige DOS sesiones independientes; «update» (mejora de
    una skill del catálogo con UNA ocurrencia fundamentada) se aprueba como una reparación: versión exacta, cambios prohibidos,
    regresión y revisión explícita si amplía capacidades o la skill ya concede herramientas/permisos.
  · `fingerprints()`: huellas de lo pendiente, aplicado o revertido; volver a analizar (o reiniciar) no lo repite.
  · Aprobar con `op_id` es idempotente: tras un timeout, repetir la misma operación devuelve el resultado sin escribir otra versión
    (y si el corte llegó después de escribir, se reconcilia con el texto en disco).
  · Tras escribir: si la skill queda mal formada (lint con errores nuevos) o el gate NEW-112 (`gate`) dice que empeora, se vuelve
    sola a la versión anterior (`rolled_back`). Una skill fijada (pin, `skills/usage.py`) no se parchea ni se retira sola.
  · Una skill nueva aprendida queda con origen `learned` y revisión humana hecha, pero PENDIENTE (solo /nombre) hasta que un gate
    REAL de NEW-112 apruebe ese SKILL.md exacto (`python -m eval.skills_gate … --record`), como las importadas (NEW-111).
"""
from __future__ import annotations

import hashlib
import threading
import time
import uuid
from pathlib import Path

CORRECTION_WEIGHT = 3
RETIRE_FAIL = 2
PROMOTE_OK = 3
TRIAL_DAYS = 21
MAX_PROPOSALS = 200
STATES = ("proposed", "rejected", "approved", "rolled_back")
LEARNED_ORIGIN = "learned"
DEDUP_STATES = ("proposed", "approved", "rolled_back")
TRIAL_STATES = ("trial", "ready", "promoted", "retired", "expired", "reverted")


class LearnError(Exception):
    """`key` es la clave de error que devuelve la ruta (err.*)."""

    def __init__(self, key: str, detail=None):
        super().__init__(key)
        self.key, self.detail = key, detail


def text_sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def skill_text(reg, skill_id: str) -> str | None:
    """SKILL.md actual de una skill del usuario (None si no existe o no es del usuario)."""
    sk = reg.get(skill_id) if reg is not None else None
    if not sk or not sk.user_created or not getattr(reg, "user_skills_dir", None):
        return None
    f = Path(reg.user_skills_dir) / skill_id / "SKILL.md"
    return f.read_text(encoding="utf-8") if f.is_file() else None


# ── evaluación antes de aceptar ──────────────────────────────────────────────────────────────────────────────────
def evaluate(payload: dict, known_tools: set[str] | None = None) -> dict:
    """Puertas mecánicas (no opina un modelo). `passed` False = no llega nunca a las skills."""
    from app.providers import sensitivity
    from app.skills import drafts, from_runs
    p: list[str] = []
    name, desc, body = str(payload.get("name") or ""), str(payload.get("description") or ""), str(payload.get("body") or "")
    p += drafts.validate_draft(name, desc, body, known_tools)
    limpio = body.replace("[oculto:", "[")
    if sensitivity.classify(limpio).level >= 3:
        p.append("contiene datos privados o credenciales: no se puede guardar")
    bad = from_runs.suspicious(body + "\n" + desc)
    if bad:
        p.append("contenido sospechoso (" + ", ".join(bad) + ")")
    kind = payload.get("kind")
    if kind in ("repair", "update"):
        if kind == "repair" and not payload.get("reproduced"):
            p.append("el fallo no se ha reproducido: no se culpa al procedimiento")
        if kind == "update" and not payload.get("evidence"):
            p.append("sin evidencia citada (sesión/paso): se descarta")
        if not (payload.get("regression") or {}).get("passed", False):
            p.append("rompe casos que antes funcionaban")
        for f in payload.get("forbidden") or []:
            if f not in (payload.get("authorized") or []):
                p.append(f"cambio prohibido sin autorización: {f}")
    else:
        if int(payload.get("support") or 0) < from_runs.MIN_RUNS:
            p.append(f"se repite en menos de {from_runs.MIN_RUNS} ejecuciones correctas")
        elif "independent" in payload and int(payload.get("independent") or 0) < from_runs.MIN_RUNS:
            p.append(f"se repite en menos de {from_runs.MIN_RUNS} sesiones independientes")
        if not (payload.get("sources") or payload.get("evidence")):
            p.append("sin evidencia citada (sesión/paso): se descarta")
        if not payload.get("activation"):
            p.append("sin ejemplos de activación")
    return {"passed": not p, "problems": p}


def fingerprint(payload: dict) -> str:
    """NEW-113: misma propuesta = mismo tipo, skill, procedimiento y evidencia (las ejecuciones citadas)."""
    kind = str(payload.get("kind") or "new")
    sid = str(payload.get("skill_id") or payload.get("name") or "")
    runs = sorted({str(x.get("run_id") or "") for x in (payload.get("evidence") or payload.get("sources") or [])})
    if kind == "repair":
        f = payload.get("failure") or {}
        key = [kind, sid, str(payload.get("base_version") or ""), str(f.get("tool") or ""), str(f.get("signature") or "")]
    else:
        key = [kind, sid, "|".join(payload.get("pattern") or []), str(payload.get("base_version") or ""), *runs]
    return text_sha("\x1f".join(key))


# ── almacén ──────────────────────────────────────────────────────────────────────────────────────────────────────
class LearningStore:
    def __init__(self, path: Path | str, now=time.time):
        self.path = Path(path)
        self._now = now
        self._lock = threading.RLock()

    def _load(self) -> dict:
        import json
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        d.setdefault("proposals", {})
        d.setdefault("trials", {})
        return d

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json   # CORE-04
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, d, ensure_ascii=False)

    @staticmethod
    def _hist(entry: dict, event: str, ts: float, **kw) -> None:
        entry.setdefault("history", []).append({"ts": ts, "event": event, **kw})

    # propuestas
    def fingerprints(self) -> set[str]:
        """NEW-113: huellas de lo pendiente, aplicado o revertido solo (un rechazo humano no impide volver a proponerlo)."""
        return {fingerprint(x.get("payload") or {}) for x in self._load()["proposals"].values() if x.get("status") in DEDUP_STATES}

    def add_proposal(self, payload: dict, *, known_tools: set[str] | None = None, source: str = "manual") -> dict:
        with self._lock:
            d = self._load()
            now = self._now()
            fp = fingerprint(payload)
            prev = next((x for x in d["proposals"].values()
                         if x.get("status") in DEDUP_STATES and fingerprint(x.get("payload") or {}) == fp), None)
            if prev is not None:                         # NEW-113: la misma propuesta no se repite (ni tras reiniciar)
                return {**prev, "duplicate": True}
            pid = uuid.uuid4().hex[:12]
            e = {"id": pid, "kind": payload.get("kind", "new"), "skill_id": payload.get("skill_id") or payload.get("name"),
                 "status": "proposed", "source": source, "created": now, "payload": payload,
                 "evaluation": evaluate(payload, known_tools)}
            self._hist(e, "proposed", now, source=source)
            d["proposals"][pid] = e
            viejas = sorted((x for x in d["proposals"].values() if x["status"] != "proposed"), key=lambda x: x["created"])
            for x in viejas[:max(0, len(d["proposals"]) - MAX_PROPOSALS)]:
                d["proposals"].pop(x["id"], None)
            self._save(d)
            return e

    def get(self, pid: str) -> dict:
        e = self._load()["proposals"].get(pid)
        if not e:
            raise LearnError("err.learn_not_found")
        return e

    def reject(self, pid: str, by: str = "user") -> dict:
        with self._lock:
            d = self._load()
            e = d["proposals"].get(pid)
            if not e:
                raise LearnError("err.learn_not_found")
            if e["status"] != "proposed":
                raise LearnError("err.learn_state")
            e["status"] = "rejected"
            self._hist(e, "rejected", self._now(), by=by)
            self._save(d)
            return e

    def approve(self, pid: str, reg, *, approved, known_tools: set[str] | None = None, edits: dict | None = None,
                authorize=(), capability_ack: bool = False, op_id: str | None = None, gate=None) -> dict:
        """Única vía de activación. Vuelve a evaluar (con las ediciones del usuario) antes de escribir nada.
        `op_id`: clave de idempotencia (NEW-114). `gate(reg, skill_id, previous_body) -> {passed, reasons, real?, sha256?}`:
        evals NEW-112 tras escribir; si no pasa, se vuelve a la versión anterior."""
        from app.skills import drafts, repair
        if approved is not True:
            raise LearnError("err.learn_approval")
        op = str(op_id or "")[:80]
        with self._lock:
            d = self._load()
            e = d["proposals"].get(pid)
            if not e:
                raise LearnError("err.learn_not_found")
            done = (d.get("ops") or {}).get(op) if op else None
            if done and done.get("proposal") == pid:     # repetición tras un timeout: mismo resultado, nada se escribe
                t = d["trials"].get(done.get("skill_id")) or {}
                return {**t, "replayed": True} if t else {"status": e["status"], "replayed": True}
            if e["status"] != "proposed":
                raise LearnError("err.learn_state")
            pl = dict(e["payload"])
            for k in ("body", "description"):
                if edits and isinstance(edits.get(k), str):
                    pl[k] = edits[k]
            sid = pl["skill_id"] if pl.get("kind") in ("repair", "update") else pl["name"]
            from app.skills.usage import UsageStore
            if pl.get("kind") in ("repair", "update") and sid in UsageStore.beside(self.path).pins():
                raise LearnError("err.learn_state", ["skill fijada: no se modifica"])
            ap = e.get("applying") or {}
            if op and ap.get("op") == op and reg.get(sid) is not None and text_sha(reg.get(sid).body.strip()) == ap.get("body_sha"):
                hist = reg.history(sid)                           # se escribió antes del corte: reconciliar sin otra versión
                return self._finish(d, e, reg, pl, sid, hist[0]["version"] if (pl.get("kind") in ("repair", "update") and hist) else None, op)
            if pl.get("kind") in ("repair", "update"):
                actual = skill_text(reg, pl["skill_id"])
                if actual is None or text_sha(actual) != pl.get("base_version"):
                    raise LearnError("err.learn_stale")
                chk = repair.check_changes(pl["base_body"], pl["body"], pl.get("base_allowed_tools") or [], pl.get("allowed_tools") or [])
                pl["forbidden"], pl["capability"] = chk["forbidden"], chk["capability"]
                pl["authorized"] = [a for a in authorize or () if a in chk["forbidden"]]
                pl["regression"] = repair.regression(pl.get("regression_cases") or [], pl["base_body"], pl["body"], known_tools)
            ev = evaluate(pl, known_tools)
            if not ev["passed"]:
                e["evaluation"] = ev
                self._save(d)
                raise LearnError("err.learn_quality", ev["problems"])
            existing = reg.get(sid)
            if existing is not None and not existing.user_created:
                raise LearnError("err.learn_state")
            if pl.get("kind") in ("repair", "update"):
                cap = list(pl.get("capability") or [])
                if existing is not None and (existing.allowed_tools or (existing.metadata or {}).get("andromeda-network")):
                    cap.append("la skill concede herramientas o permisos: ningún cambio sin revisión explícita")
                pl["capability"] = cap
                if cap and capability_ack is not True:
                    raise LearnError("err.learn_capability", cap)
            from app.skills import lint
            antes = {f.rule for f in lint.lint_folder(Path(existing.path).parent) if f.level == "error"} if existing is not None else set()
            previous = (reg.history(sid) or [{}])[0].get("version") if existing is not None else None
            e["applying"] = {"op": op, "body_sha": text_sha((pl.get("body") or "").strip()), "ts": self._now()}
            self._save(d)
            try:
                if pl.get("kind") in ("repair", "update"):
                    meta = dict(existing.metadata or {})
                    reg.save_user_skill(skill_id=sid, name=sid, description=existing.description, body=pl["body"], extra_meta=meta)
                else:
                    drafts.save_approved(reg, pl["name"], pl["description"], pl["body"], True, known_tools, origin="runs")
            except (ValueError, RuntimeError) as exc:
                e.pop("applying", None)
                self._save(d)
                raise LearnError("err.learn_quality", [str(exc)]) from exc
            hist = reg.history(sid)
            previous = hist[0]["version"] if (existing is not None and hist) else None
            # NEW-114: comprobar DESPUÉS de escribir; mal formada o peor en evals → volver sola a la versión anterior
            problemas = []
            sk_new = reg.get(sid)
            if sk_new is None:
                problemas.append("la skill no carga tras el cambio")
            else:
                nuevos = sorted({f.rule for f in lint.lint_folder(Path(sk_new.path).parent) if f.level == "error"} - antes)
                problemas += [f"mal formada tras el cambio (lint: {r})" for r in nuevos]
            g = None
            if not problemas and gate is not None:
                g = gate(reg, sid, existing.body if existing is not None else None)
                if not (g or {}).get("passed"):
                    problemas += ["evals NEW-112: " + str(m) for m in ((g or {}).get("reasons") or ["no pasa el gate"])]
            if problemas:
                self._undo(reg, {"skill_id": sid, "previous_version": previous})
                now = self._now()
                e["status"], e["evaluation"] = "rolled_back", {"passed": False, "problems": problemas}
                e.pop("applying", None)
                self._hist(e, "rolled_back", now, problems=problemas[:5])
                self._save(d)
                raise LearnError("err.learn_quality", problemas)
            return self._finish(d, e, reg, pl, sid, previous, op, ev=ev, g=g)

    def _finish(self, d: dict, e: dict, reg, pl: dict, sid: str, previous, op: str, ev: dict | None = None, g: dict | None = None) -> dict:
        with self._lock:
            pid = e["id"]
            if pl.get("kind", "new") == "new" and getattr(reg, "user_skills_dir", None):
                from app.skills.loader import _read_origins, _write_origin
                if sid not in _read_origins(reg.user_skills_dir):
                    rec = {"origin": LEARNED_ORIGIN, "review": "accepted", "proposal": pid}
                    if g and g.get("real") and g.get("passed") and g.get("sha256"):
                        rec["gate"] = {"passed": True, "sha256": g["sha256"], "model": g.get("model")}
                    _write_origin(reg.user_skills_dir, sid, rec)   # pendiente (solo /nombre) hasta un gate REAL de ESTE SKILL.md
                    reg.reload()
            ev = ev or e.get("evaluation") or {"passed": True, "problems": []}
            e.pop("applying", None)
            if op:
                d.setdefault("ops", {})[op] = {"proposal": pid, "skill_id": sid}
                for k in list(d["ops"])[:-500]:
                    d["ops"].pop(k, None)
            now = self._now()
            e["status"], e["payload"], e["evaluation"] = "approved", pl, ev
            self._hist(e, "approved", now, by="user")
            t = {"skill_id": sid, "proposal": pid, "kind": pl.get("kind", "new"), "status": "trial", "started": now,
                 "previous_version": previous, "version": text_sha(skill_text(reg, sid) or ""), "ok_w": 0, "fail_w": 0,
                 "uses": 0, "runs": [], "feedback": [], "last_used": None}
            self._hist(t, "trial_start", now)
            old = d["trials"].get(sid)
            if old:
                t["history"] = (old.get("history") or [])[-30:] + t["history"]
            d["trials"][sid] = t
            self._save(d)
            return t

    # prueba
    def assess(self, t: dict, now: float | None = None) -> str:
        if t.get("status") != "trial":
            return t.get("status", "")
        now = self._now() if now is None else now
        if t["fail_w"] >= RETIRE_FAIL and t["fail_w"] > t["ok_w"]:
            return "retire"
        if t["ok_w"] >= PROMOTE_OK and t["fail_w"] * 2 < t["ok_w"]:
            return "promote"
        if now - (t.get("last_used") or t["started"]) > TRIAL_DAYS * 86400:
            return "expire"
        return "keep"

    def view(self) -> dict:
        d = self._load()
        now = self._now()
        props = sorted(d["proposals"].values(), key=lambda x: -x["created"])
        trials = []
        for t in d["trials"].values():
            trials.append({**{k: v for k, v in t.items() if k != "runs"}, "recommendation": self.assess(t, now)})
        return {"proposals": props, "trials": sorted(trials, key=lambda x: -x["started"]),
                "rules": {"correction_weight": CORRECTION_WEIGHT, "retire_fail": RETIRE_FAIL, "promote_ok": PROMOTE_OK, "trial_days": TRIAL_DAYS}}

    def _trial(self, d: dict, sid: str) -> dict:
        t = d["trials"].get(sid)
        if not t:
            raise LearnError("err.learn_not_found")
        return t

    def feedback(self, sid: str, ok: bool, note: str = "") -> dict:
        from app.skills.from_runs import scrub
        with self._lock:
            d = self._load()
            t = self._trial(d, sid)
            if t["status"] not in ("trial", "ready"):
                raise LearnError("err.learn_state")
            now = self._now()
            t["ok_w" if ok else "fail_w"] += CORRECTION_WEIGHT
            t["feedback"].append({"ts": now, "ok": bool(ok), "note": scrub(str(note or ""))[0][:300]})
            t["last_used"] = now
            if t["status"] == "ready" and not ok:
                t["status"] = "trial"
            self._hist(t, "feedback", now, ok=bool(ok))
            self._save(d)
            return t

    def _undo(self, reg, t: dict) -> None:
        if t.get("previous_version"):
            reg.restore_version(t["skill_id"], t["previous_version"])
        else:
            reg.delete_user_skill(t["skill_id"])            # queda su última versión en el historial: se puede restaurar

    def sweep(self, reg, events: list[dict]) -> list[dict]:
        """Cuenta usos desde las trazas y aplica retirada/caducidad (deshacer) o marca «lista para promover»."""
        from app.skills.from_runs import runs_from_events
        runs = runs_from_events(events)
        actions = []
        with self._lock:
            d = self._load()
            now = self._now()
            from app.skills.usage import UsageStore
            fijadas = UsageStore.beside(self.path).pins()
            for t in d["trials"].values():
                if t["status"] != "trial" or t["skill_id"] in fijadas:      # NEW-114: una skill fijada no se retira sola
                    continue
                for r in runs:
                    if t["skill_id"] not in r["skills"] or r["run_id"] in t["runs"] or (r.get("ts") or 0) < t["started"]:
                        continue
                    if r["final"] is None or r["cancelled"] or r["final"] in ("stopped", "discarded"):
                        continue                                    # en curso o parada por la persona: no dice nada de la skill
                    ok = r["final"] == "done" and not r["failed"]
                    t["ok_w" if ok else "fail_w"] += 1
                    t["uses"] += 1
                    t["runs"] = (t["runs"] + [r["run_id"]])[-500:]
                    t["last_used"] = max(t.get("last_used") or 0, r.get("ts") or now)
                rec = self.assess(t, now)
                if rec in ("retire", "expire"):
                    try:
                        self._undo(reg, t)
                    except ValueError as exc:
                        self._hist(t, "undo_failed", now, error=str(exc)[:200])
                        continue
                    t["status"] = "retired" if rec == "retire" else "expired"
                    self._hist(t, t["status"], now)
                    actions.append({"skill_id": t["skill_id"], "action": t["status"]})
                elif rec == "promote":
                    t["status"] = "ready"
                    self._hist(t, "ready", now)
                    actions.append({"skill_id": t["skill_id"], "action": "ready"})
            self._save(d)
        return actions

    def promote(self, sid: str, *, approved) -> dict:
        if approved is not True:
            raise LearnError("err.learn_approval")
        with self._lock:
            d = self._load()
            t = self._trial(d, sid)
            if t["status"] != "ready":
                raise LearnError("err.learn_state")
            t["status"] = "promoted"
            self._hist(t, "promoted", self._now(), by="user")
            self._save(d)
            return t

    def revert(self, sid: str, reg) -> dict:
        with self._lock:
            d = self._load()
            t = self._trial(d, sid)
            if t["status"] not in ("trial", "ready", "promoted"):
                raise LearnError("err.learn_state")
            try:
                self._undo(reg, t)
            except ValueError as exc:
                raise LearnError("err.learn_state", [str(exc)]) from exc
            t["status"] = "reverted"
            self._hist(t, "reverted", self._now(), by="user")
            self._save(d)
            return t
