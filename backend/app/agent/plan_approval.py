"""plan_approval.py — CODE-04: aprobación del plan de Code.

El plan que se ejecuta es el que el usuario aprobó: la aprobación guarda la HUELLA (sha256 del texto normalizado) y `/api/agent/jobs`
solo acepta un plan cuya huella esté aprobada para esa conversación. Editar el plan cambia la huella, así que exige aprobarlo de nuevo.
La decisión se audita (JSONL en el directorio de datos) con huellas y recuentos, nunca con el texto del plan; en incógnito solo vive en memoria.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

DECISIONS = ("approve", "reject")
TTL_S = 24 * 3600                              # una aprobación guardada en disco caduca al día: un plan viejo no se ejecuta por sorpresa
_STEP = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+(.*\S)\s*$")


def normalize(text: str) -> str:
    return "\n".join(" ".join(line.split()) for line in str(text or "").replace("\r", "").split("\n") if line.strip())


def fingerprint(text: str) -> str:
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()[:16]


def parse_steps(text: str) -> list[str]:
    return [m.group(1) for line in str(text or "").splitlines() if (m := _STEP.match(line))]


class PlanApprovals:
    def __init__(self, log: str | Path | None):
        self.log = Path(log) if log else None
        self._ok: dict[str, dict[str, float]] = {}          # conv → {huella: instante de la aprobación}
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        """Las aprobaciones sobreviven a un reinicio: se reconstruyen repasando el registro (aprobar suma, rechazar quita, caducan a las 24 h)."""
        if self.log is None or not self.log.exists():
            return
        for line in self.log.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                conv, fp, t = str(r["conv"]), str(r["fp"]), float(r.get("t") or 0)
            except (ValueError, KeyError, TypeError):
                continue
            if r.get("decision") == "approve":
                self._ok.setdefault(conv, {})[fp] = t
            elif r.get("decision") == "reject":
                self._ok.get(conv, {}).pop(fp, None)

    def decide(self, conv: str, decision: str, proposed: str, plan: str) -> dict:
        if decision not in DECISIONS:
            raise ValueError("decisión no válida (approve|reject)")
        if not normalize(plan) or not normalize(proposed):
            raise ValueError("el plan está vacío")
        pfp, fp = fingerprint(proposed), fingerprint(plan)
        edited = pfp != fp
        now = time.time()
        row = {"t": now, "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "conv": str(conv or "agent"), "decision": decision, "edited": edited,
               "proposed_fp": pfp, "fp": fp, "steps": len(parse_steps(plan))}
        with self._lock:
            if decision == "approve":
                self._ok.setdefault(row["conv"], {})[fp] = now
            else:
                self._ok.get(row["conv"], {}).pop(fp, None)          # rechazar un plan retira su aprobación anterior
            if self.log is not None:
                self.log.parent.mkdir(parents=True, exist_ok=True)
                with self.log.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return {"status": "approved" if decision == "approve" else "rejected", "edited": edited, "fp": fp, "proposed_fp": pfp, "steps": row["steps"]}

    def is_approved(self, conv: str, plan: str, fp: str) -> bool:
        """Cierto solo si la huella enviada está aprobada para la conversación Y coincide con el texto que se va a ejecutar."""
        if not fp or fingerprint(plan) != fp:
            return False
        with self._lock:
            t = self._ok.get(str(conv or "agent"), {}).get(fp)
            return t is not None and time.time() - t < TTL_S

    def decisions(self, conv: str) -> list[dict]:
        if self.log is None or not self.log.exists():
            return []
        out = []
        for line in self.log.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("conv") == str(conv or "agent"):
                out.append(r)
        return out[-50:]
