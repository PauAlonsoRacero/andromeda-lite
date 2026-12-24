"""skills/usage.py — NEW-114: telemetría LOCAL por skill y fijado (pin). Sin contenido sensible.

Lo que se guarda (en `<datos>/skill_usage.json`) son SOLO contadores e identificadores:
  · por skill: activaciones, ejecuciones bien/mal, fallos de herramienta agrupados por (herramienta, causa) — la causa es un código
    (`missing_input`, `permission`, `bad_format`, `unknown`, `transient`), nunca el texto del error —, correcciones del usuario,
    valoración (suma y número, 1–5) y fechas de primer y último uso.
  · `seen`: ids de ejecución ya contados (la ingesta es idempotente: leer las mismas trazas dos veces no duplica).
  · `pins`: skills fijadas por la persona. Una skill fijada no la toca nada automático: ni propuestas de parche (NEW-114), ni
    retirada del ciclo a prueba (NEW-26), ni archivado o fusión de la curación (NEW-115).
Nada de peticiones, destinos, rutas, salidas ni notas: las trazas ya están en el registro de eventos; aquí solo hay recuentos.
Las fuentes son las trazas existentes (`from_runs.runs_from_events`): no hay telemetría nueva en el bucle ni proceso propio.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

FILE = "skill_usage.json"
MAX_SEEN = 5000
REPEAT = 2                         # «patrón repetido»: el mismo fallo (o corrección) al menos dos veces
_LOCKS: dict[str, threading.RLock] = {}
_GUARD = threading.Lock()


def _lock(path: Path) -> threading.RLock:
    with _GUARD:
        return _LOCKS.setdefault(str(path), threading.RLock())


def _cause(f: dict) -> str:
    from app.skills import repair
    err = f.get("error") or ""
    if repair.TRANSIENT.search(err):
        return "transient"
    return repair._cause(f)[0]


class UsageStore:
    def __init__(self, path: Path | str, now=time.time):
        p = Path(path)
        self.path = p / FILE if p.suffix != ".json" else p
        self._now = now
        self._lock = _lock(self.path)

    @classmethod
    def beside(cls, any_file: Path | str, now=time.time) -> "UsageStore":
        """El almacén que vive junto a otro archivo de datos (p. ej. `skill_learning.json`)."""
        return cls(Path(any_file).parent / FILE, now=now)

    def _load(self) -> dict:
        import json
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        d.setdefault("skills", {})
        d.setdefault("seen", [])
        d.setdefault("pins", [])
        return d

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, d, ensure_ascii=False)

    @staticmethod
    def _entry(d: dict, sid: str, now: float) -> dict:
        e = d["skills"].setdefault(sid, {})
        for k, v in (("activations", 0), ("ok", 0), ("fail", 0), ("tool_failures", {}), ("corrections", 0),
                     ("rating_sum", 0), ("rating_n", 0), ("first_seen", now), ("last_used", None)):
            e.setdefault(k, v)
        return e

    # ── ingesta (idempotente) ───────────────────────────────────────────────────────────────────────────────────────
    def ingest(self, runs: list[dict]) -> int:
        """Cuenta las ejecuciones TERMINADAS que cargaron alguna skill. Devuelve cuántas ejecuciones nuevas se contaron."""
        with self._lock:
            d = self._load()
            seen = set(d["seen"])
            now = self._now()
            n = 0
            for r in runs or []:
                rid = str(r.get("run_id") or "")
                if not rid or rid in seen or not r.get("skills"):
                    continue
                if r.get("final") is None or r.get("cancelled") or r.get("final") in ("stopped", "discarded"):
                    continue                                 # en curso o parada por la persona: no dice nada de la skill
                ok = r.get("final") == "done" and not r.get("failed")
                ts = r.get("ts") if isinstance(r.get("ts"), (int, float)) else now
                for sid in r["skills"]:
                    e = self._entry(d, str(sid)[:80], now)
                    e["activations"] += 1
                    e["ok" if ok else "fail"] += 1
                    e["last_used"] = max(e.get("last_used") or 0, ts)
                    for f in r.get("failed") or []:
                        tool = str(f.get("tool") or "?")[:60]
                        c = _cause(f)
                        e["tool_failures"].setdefault(tool, {})
                        e["tool_failures"][tool][c] = e["tool_failures"][tool].get(c, 0) + 1
                seen.add(rid)
                d["seen"].append(rid)
                n += 1
            d["seen"] = d["seen"][-MAX_SEEN:]
            if n:
                self._save(d)
            return n

    def feedback(self, sid: str, *, ok: bool, rating: int | None = None) -> dict:
        """Corrección (ok=False) o confirmación del usuario y valoración opcional 1–5. No se guarda texto."""
        with self._lock:
            d = self._load()
            e = self._entry(d, str(sid)[:80], self._now())
            if not ok:
                e["corrections"] += 1
            if isinstance(rating, int) and not isinstance(rating, bool) and 1 <= rating <= 5:
                e["rating_sum"] += rating
                e["rating_n"] += 1
            self._save(d)
            return dict(e)

    # ── fijar ───────────────────────────────────────────────────────────────────────────────────────────────────────
    def pins(self) -> set[str]:
        return set(self._load()["pins"])

    def pin(self, sid: str, pinned: bool) -> list[str]:
        with self._lock:
            d = self._load()
            s = set(d["pins"])
            (s.add if pinned else s.discard)(str(sid)[:80])
            d["pins"] = sorted(s)
            self._save(d)
            return d["pins"]

    # ── lectura ────────────────────────────────────────────────────────────────────────────────────────────────────
    def get(self, sid: str) -> dict:
        return dict(self._load()["skills"].get(sid) or {})

    def view(self) -> dict:
        d = self._load()
        return {"skills": d["skills"], "pins": d["pins"], "runs_counted": len(d["seen"]), "repeat": REPEAT}

    def patterns(self, sid: str) -> list[dict]:
        """Patrones REPETIDOS que justifican proponer un parche: el mismo fallo no temporal ≥ REPEAT veces, o ≥ REPEAT correcciones."""
        e = self.get(sid)
        out = []
        for tool, causes in sorted((e.get("tool_failures") or {}).items()):
            for c, n in sorted(causes.items()):
                if c != "transient" and n >= REPEAT:
                    out.append({"kind": "tool_failure", "tool": tool, "cause": c, "count": n})
        if (e.get("corrections") or 0) >= REPEAT:
            out.append({"kind": "corrections", "count": e["corrections"]})
        return out


# ── destilación (job en la cola existente; ver `routes/skill_learning.py` → POST /distill) ───────────────────────────────
def distill(reg, usage: UsageStore, store, runs: list[dict], *, known_tools: set[str] | None = None) -> dict:
    """Cuenta las trazas y, SOLO para patrones repetidos, propone un parche mínimo con el generador de NEW-20 (`repair`).
    Nunca aplica nada: las propuestas van al ciclo de `trial.py` (aprobación, diff, evals y rollback). Fijadas: no se tocan."""
    from app.skills import repair
    from app.skills.trial import skill_text
    usage.ingest(runs)
    pins = usage.pins()
    out: dict = {"proposals": [], "skipped": []}
    for sid, sk in sorted((getattr(reg, "skills", None) or {}).items()):
        pats = usage.patterns(sid) if sk.user_created else []
        if not pats:
            continue
        if sid in pins:
            out["skipped"].append({"skill_id": sid, "reason": "pinned"})
            continue
        text = skill_text(reg, sid)
        if text is None:
            continue
        corr = repair.correlate(sid, runs, text, since=repair.version_since(reg, sid))
        res = repair.propose_repair(sid, base_body=sk.body, description=sk.description, allowed_tools=sk.allowed_tools,
                                    correlation=corr, known_tools=known_tools)
        corr_pat = next((p for p in pats if p["kind"] == "corrections"), None)
        if not res["ok"] and corr_pat:
            n = corr_pat["count"]
            fake = {"tool": "resultado", "signature": "corregido por la persona", "count": n, "reproduced": True, "transient": False,
                    "error": "", "target": "", "runs": []}
            body = repair._add_to_section(sk.body, "Errores comunes", f"- El resultado fue corregido por la persona {n} veces con esta "
                                                                        "versión: confírmalo con ella antes de darlo por bueno.")
            res = repair.propose_repair(sid, base_body=sk.body, description=sk.description, allowed_tools=sk.allowed_tools,
                                        correlation={**corr, "failures": [fake]}, proposed_body=body, known_tools=known_tools)
        if not res["ok"]:
            out["skipped"].append({"skill_id": sid, "reason": res["reason"]})
            continue
        e = store.add_proposal(res, known_tools=known_tools, source="distill")
        if e.get("duplicate"):
            out["skipped"].append({"skill_id": sid, "reason": "already_proposed"})
        else:
            out["proposals"].append(e)
    return out
