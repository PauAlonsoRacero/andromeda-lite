"""browser/handoff.py — NEW-15: cesión del navegador al usuario y vuelta al agente, sobre el navegador aislado existente.

No hay motor nuevo: el agente usa el MCP de Playwright (config/mcp_servers.yaml) y este módulo solo decide si sus llamadas pueden
pasar (`gate`, desde mcp/executor) y a qué estado del navegador quedan atadas sus aprobaciones (`approval_tag`).

Máquina de estados (una por aplicación: hay un solo navegador del agente):
    agent → paused → human → revalidating → agent          (cancel desde paused/human/revalidating → cancelled → reset → agent)
Al ceder se guarda una HUELLA de la página (origen, pestaña, formulario, destinatario, importe). Al devolver se compara con la
nueva: si algo cambió, la vuelta exige confirmación explícita y la GENERACIÓN sube — toda aprobación pendiente de una llamada del
navegador lleva la generación en su contexto (mcp/executor.approval_context), así que ninguna aprobación obsoleta se hereda.
Mientras la persona controla (o se revalida, o se canceló) el agente no puede usar el navegador.

Credenciales: la huella nunca guarda valores de campos (solo nombres/tipos; los de tipo contraseña ni eso); el estado de la página
sale del propio navegador (`browser_snapshot`) o de la persona. Detectar formularios, destinatarios o importes es una AYUDA
heurística, no una garantía contra phishing.

Resultado desconocido: una acción del navegador con efectos (clic, escribir, enviar formulario…) que falla por tiempo o conexión
queda «unknown» en el libro de acciones; la MISMA acción no se repite hasta que la persona lo autorice (`clear_unknown`).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from urllib.parse import urlsplit

STATES = ("agent", "paused", "human", "revalidating", "cancelled")
FIELDS = ("origin", "tab", "form", "recipient", "amount")
EFFECT_TOOLS = {"browser_click", "browser_type", "browser_fill_form", "browser_press_key", "browser_select_option",
                "browser_file_upload", "browser_handle_dialog", "browser_evaluate", "browser_drag", "browser_run_code"}
_UNKNOWN_HINTS = re.compile(r"time ?out|timed out|tiempo|disconnect|desconect|closed|connection|conexi", re.I)
_AMOUNT = re.compile(r"(?:[€$£]\s?\d[\d.,]*|\d[\d.,]*\s?(?:€|eur|usd|\$|£))", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")


class HandoffError(Exception):
    def __init__(self, key: str):
        self.key = key
        super().__init__(key)


def is_browser_server(server_id: str | None) -> bool:
    return bool(server_id) and str(server_id).lower().startswith("playwright")


def _origin(url: str) -> str:
    try:
        u = urlsplit(str(url or ""))
        return f"{u.scheme}://{(u.hostname or '').lower()}" + (f":{u.port}" if u.port else "")
    except ValueError:
        return ""


def page_from_snapshot(text: str) -> dict:
    """Estado a partir del texto de `browser_snapshot` de Playwright MCP (heurístico). Sin valores de campos."""
    t = str(text or "")
    url = (re.search(r"Page URL:\s*(\S+)", t) or [None, ""])[1]
    tab = (re.search(r"\[(?:current|actual)\]\s*.*?\((\S+)\)", t) or re.search(r"Page Title:\s*(.+)", t) or [None, ""])[1]
    campos = sorted(set(re.findall(r"- (textbox|combobox|checkbox|radio|spinbutton|button) \"([^\"]{0,60})\"", t)))
    campos = [f"{k}:{n}" for k, n in campos if not re.search(r"pass|contrase", n, re.I)]
    return {"url": url, "tab": str(tab).strip()[:120], "form": campos, "recipient": sorted(set(_EMAIL.findall(t)) | set(_IBAN.findall(t)))[:10],
            "amount": sorted(set(a.strip() for a in _AMOUNT.findall(t)))[:10]}


def fingerprint(page: dict) -> dict:
    p = page or {}
    form = p.get("form") or []
    form = [str(f) for f in form if not re.search(r"pass|contrase", str(f), re.I)]       # credenciales: ni el nombre del campo
    return {"origin": _origin(p.get("url") or p.get("origin") or ""), "tab": str(p.get("tab") or "")[:120],
            "form": hashlib.sha256(json.dumps(sorted(form)).encode()).hexdigest()[:16] if form else "",
            "recipient": sorted(str(x).lower() for x in (p.get("recipient") or []))[:10] if isinstance(p.get("recipient"), list)
            else ([str(p["recipient"]).lower()] if p.get("recipient") else []),
            "amount": sorted(str(x) for x in (p.get("amount") or []))[:10] if isinstance(p.get("amount"), list)
            else ([str(p["amount"])] if p.get("amount") else [])}


class Handoff:
    def __init__(self, clock=time.time):
        self.clock = clock
        self._lock = threading.RLock()
        self.reset(_log=False)
        self.history: list[dict] = []

    # ── estado ───────────────────────────────────────────────────────────────────────────────────
    def reset(self, _log: bool = True) -> dict:
        with self._lock:
            gen = getattr(self, "generation", 0) + (1 if _log else 0)
            self.state, self.generation, self.before, self.after, self.changes = "agent", gen, None, None, []
            self.reason, self.ledger = "", []
            if _log:
                self._log("reset")
            return self.snapshot()

    def _log(self, ev: str, **kw) -> None:
        self.history = (getattr(self, "history", []) + [{"ts": round(self.clock(), 3), "event": ev, **kw}])[-50:]

    def snapshot(self) -> dict:
        return {"state": self.state, "generation": self.generation, "reason": self.reason, "before": self.before,
                "after": self.after, "changes": self.changes, "actions": list(self.ledger[-30:]),
                "history": list(getattr(self, "history", [])[-20:])}

    def _move(self, frm: tuple, to: str) -> None:
        if self.state not in frm:
            raise HandoffError("err.handoff_bad_state")
        self.state = to

    def pause(self, page: dict | None, reason: str = "") -> dict:
        """agent → paused: el agente (o la persona) pide ceder. Se guarda la huella de partida."""
        with self._lock:
            self._move(("agent",), "paused")
            self.before, self.after, self.changes = fingerprint(page or {}), None, []
            self.reason = re.sub(r"[\r\n]+", " ", str(reason or ""))[:200]
            self._log("pause", reason=self.reason)
            return self.snapshot()

    def take(self) -> dict:
        with self._lock:
            self._move(("paused",), "human")
            self._log("human")
            return self.snapshot()

    def release(self, page: dict | None) -> dict:
        """human → revalidating: compara la huella; nunca vuelve sola al agente."""
        with self._lock:
            self._move(("human",), "revalidating")
            self.after = fingerprint(page or {})
            self.changes = [f for f in FIELDS if (self.before or {}).get(f) != self.after.get(f)]
            self._log("release", changes=self.changes)
            return self.snapshot()

    def resume(self, *, confirm_changes: bool = False) -> dict:
        """revalidating → agent. Con cambios hace falta confirmarlos. Siempre sube la generación: lo aprobado antes no vale."""
        with self._lock:
            if self.state != "revalidating":
                raise HandoffError("err.handoff_bad_state")
            if self.changes and not confirm_changes:
                raise HandoffError("err.handoff_changes_unconfirmed")
            self.state, self.generation = "agent", self.generation + 1
            self._log("resume", changes=self.changes)
            return self.snapshot()

    def cancel(self) -> dict:
        """Cancela la tarea del navegador desde cualquier punto de la cesión. Lo ya hecho queda listado en `actions`."""
        with self._lock:
            self._move(("paused", "human", "revalidating"), "cancelled")
            self.generation += 1
            self._log("cancel")
            return self.snapshot()

    # ── llamadas del agente ──────────────────────────────────────────────────────────────────────
    @staticmethod
    def _digest(tool: str, args: dict) -> str:
        return hashlib.sha256((tool + "\x00" + json.dumps(args or {}, sort_keys=True, default=str)).encode()).hexdigest()[:16]

    def approval_tag(self) -> str:
        return f"g{self.generation}"

    def gate(self, tool: str, args: dict | None) -> str | None:
        """None si el agente puede ejecutar; si no, el motivo (texto para el modelo)."""
        with self._lock:
            base = str(tool).split("__")[-1]
            if self.state != "agent":
                return {"paused": "el navegador está cedido a la persona (pausa): espera a que lo devuelva",
                        "human": "la persona tiene el control del navegador: espera a que lo devuelva",
                        "revalidating": "la persona está revisando los cambios antes de devolverte el navegador",
                        "cancelled": "la tarea del navegador se canceló; no sigas con ella"}[self.state]
            from app.browser import policy as _pol                  # SA2-03: destino de la navegación (file://, LAN, Andromeda)
            if (motivo := _pol.navigation_problem(base, args)) is not None:
                return f"navegación bloqueada: {motivo}"
            if base in EFFECT_TOOLS:
                d = self._digest(base, args or {})
                if any(e["digest"] == d and e["outcome"] == "unknown" for e in self.ledger):
                    return ("esta misma acción ya se intentó y su resultado es DESCONOCIDO: no se repite. Comprueba el estado "
                            "con browser_snapshot y, si hace falta, pide a la persona que decida")
            return None

    def record(self, tool: str, args: dict | None, *, ok: bool, error: str = "") -> str:
        base = str(tool).split("__")[-1]
        if base not in EFFECT_TOOLS:
            return "ok" if ok else "error"
        outcome = "ok" if ok else ("unknown" if _UNKNOWN_HINTS.search(error or "") else "error")
        with self._lock:
            self.ledger.append({"ts": round(self.clock(), 3), "tool": base, "digest": self._digest(base, args or {}),
                                "outcome": outcome, "generation": self.generation})
            self.ledger = self.ledger[-200:]
        return outcome

    def clear_unknown(self, digest: str) -> bool:
        """La persona comprobó el resultado: la acción vuelve a estar permitida."""
        with self._lock:
            n = 0
            for e in self.ledger:
                if e["digest"] == digest and e["outcome"] == "unknown":
                    e["outcome"], n = "checked", n + 1
            return bool(n)


HANDOFF = Handoff()
