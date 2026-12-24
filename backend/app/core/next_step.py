"""core/next_step.py — NEW-02: proponer el siguiente paso útil (propuestas de ACCIÓN, no de texto).

`routes/suggest.py` (preguntas de seguimiento por modelo) y `skills/drafts.SuggestPrefs` (skills sugeridas) siguen igual. Esto
añade un generador ACOTADO de propuestas de acción con disparadores DETERMINISTAS (sin modelo: la inferencia no aporta aquí lo
bastante para pagar su coste; queda fuera a propósito):

  · Disparadores (`TRIGGERS`): tras `create_document`/`create_presentation` correctos → revisar la exportación (read_document);
    tras `write_file`/`edit_file`/`apply_patch` correctos → revisar el archivo cambiado (read_file). Se alimentan del hook
    `post_tool` del motor interno (`install`), solo en conversaciones con id (incógnito o sin conversación: nada).
  · Cada propuesta lleva evidencia (herramienta + nombre de archivo, NUNCA contenido ni resultado), operación concreta
    (herramienta + argumentos), ámbito (conversación), coste estimado y caducidad (TTL).
  · Ruido: la misma (disparador, destino) aparece UNA vez; tope por hora; silenciar un disparador (con o sin plazo); horas de
    silencio (no se crea nada, no se encola); apagado global.
  · Invalidación: una propuesta es de UNA conversación y de UNA huella del destino (tamaño+mtime). Cambiar de conversación
    (`invalidate_other`) o que cambie el destino la deja `stale`; caducar la deja `expired`.
  · Aceptar NO ejecuta ni autoriza: devuelve la operación con los argumentos ACTUALES para que pase por la autorización normal
    (permisos/hooks del agente). Una propuesta antigua no conserva autorización. Descartar o ignorar no ejecuta nada (el
    silencio nunca equivale a aceptar).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

TTL = 1800.0
MAX_ACTIVE = 20
MAX_OUTCOMES = 300       # NEW-71: desenlaces recordados (solo disparador, desenlace y hora: nunca contenido)
MAX_HISTORY = 50         # NEW-71: versiones anteriores de las reglas (para revertir)
RULE_WINDOW = 5          # NEW-71: se miran los últimos N desenlaces de cada disparador…
RULE_MIN_NEGATIVE = 3    # …y si al menos M fueron rechazo/ignorado sin ninguna aceptación reciente, se PROPONE silenciarlo
RULE_MUTE_DAYS = 7
MAX_SEEN = 500
DEFAULT_PREFS = {"enabled": True, "per_hour": 3, "quiet": None, "muted": {}}

# disparador → (herramientas que lo activan, operación propuesta, coste estimado)
TRIGGERS = {
    "review_export": ({"create_document", "edit_document", "create_presentation"}, "read_document", "low"),
    "review_change": ({"write_file", "edit_file", "apply_patch"}, "read_file", "low"),
}
_PATH_KEYS = ("path", "output", "output_path", "file", "filename")


class NextStepError(Exception):
    def __init__(self, key: str, status: int = 400):
        self.key, self.status = key, status
        super().__init__(key)


def _fingerprint(path: str) -> str:
    try:
        st = Path(path).stat()
        base = f"{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        base = "missing"
    return hashlib.sha256(f"{path}|{base}".encode()).hexdigest()[:16]


def _target(args: dict, result) -> str:
    for k in _PATH_KEYS:
        v = args.get(k) if isinstance(args, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()[:500]
    if isinstance(result, dict):
        for k in _PATH_KEYS:
            v = result.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()[:500]
    return ""


def _failed(result) -> bool:
    if isinstance(result, dict):
        return result.get("ok") is False or bool(result.get("error"))
    s = str(result or "")[:200].lower()
    return s.startswith(("error", "err.", "toolerror"))


class NextSteps:
    def __init__(self, path: Path | str, clock=time.time, root: Path | str | None = None):
        self.path = Path(path)
        self.clock = clock
        self.root = Path(root) if root else None        # para resolver rutas relativas al calcular la huella
        self._lock = threading.RLock()

    # ── estado ───────────────────────────────────────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        prefs = {**DEFAULT_PREFS, **(d.get("prefs") or {})}
        return {"prefs": prefs, "items": list(d.get("items") or []), "seen": list(d.get("seen") or []),
                "shown": list(d.get("shown") or []), "outcomes": list(d.get("outcomes") or []),
                "history": list(d.get("history") or []), "version": int(d.get("version") or 0)}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d["items"] = d["items"][-MAX_ACTIVE:]
        d["seen"] = d["seen"][-MAX_SEEN:]
        d["outcomes"] = d.get("outcomes", [])[-MAX_OUTCOMES:]
        d["history"] = d.get("history", [])[-MAX_HISTORY:]
        atomic_write_json(self.path, d, ensure_ascii=False, indent=1)

    def _abs(self, p: str) -> str:
        q = Path(p)
        return str(q if q.is_absolute() or self.root is None else self.root / q)

    def _quiet(self, prefs: dict) -> bool:
        q = prefs.get("quiet")
        if not (isinstance(q, list) and len(q) == 2):
            return False
        h = time.localtime(self.clock()).tm_hour
        a, b = int(q[0]) % 24, int(q[1]) % 24
        return (a <= h < b) if a <= b else (h >= a or h < b)

    # ── generación ───────────────────────────────────────────────────────────────────────────────
    def observe(self, tool: str, args: dict, result, conv: str) -> dict | None:
        """Disparador determinista. Devuelve la propuesta creada o None (y el motivo NO se filtra a nadie)."""
        if not conv:
            return None                                             # incógnito / sin conversación: nunca
        trig = next((k for k, (tools, _, _) in TRIGGERS.items() if tool in tools), None)
        if not trig or _failed(result):
            return None
        target = _target(args or {}, result)
        if not target:
            return None
        with self._lock:
            d = self._load()
            p, now = d["prefs"], self.clock()
            mute = p["muted"].get(trig)
            if not p["enabled"] or self._quiet(p) or (mute is not None and (mute == 0 or mute > now)):
                return None
            key = hashlib.sha256(f"{conv}|{trig}|{target}".encode()).hexdigest()[:16]
            if key in d["seen"]:
                return None                                         # aparece una vez
            d["shown"] = [t for t in d["shown"] if now - t < 3600]
            if len(d["shown"]) >= int(p["per_hour"]):
                return None
            _, op_tool, cost = TRIGGERS[trig]
            item = {"id": key, "trigger": trig, "conv": str(conv)[:128], "created_at": round(now, 3),
                    "expires_at": round(now + TTL, 3), "cost": cost,
                    "evidence": [{"tool": tool, "file": Path(target).name[:120]}],
                    "operation": {"tool": op_tool, "args": {"path": target}},
                    "scope": {"conv": str(conv)[:128], "path": target},
                    "fp": _fingerprint(self._abs(target))}
            self._sweep_expired(d)
            # cambio de tarea: lo de otras conversaciones se invalida; en la misma, la nueva sustituye a la del mismo disparador
            d["items"] = [i for i in d["items"] if i["conv"] == item["conv"] and i["trigger"] != trig] + [item]
            d["seen"].append(key)
            d["shown"].append(round(now, 3))
            self._save(d)
            return item

    # ── consulta y decisiones ────────────────────────────────────────────────────────────────────
    def _state(self, i: dict, conv: str) -> str:
        if self.clock() > i["expires_at"]:
            return "expired"
        if i["conv"] != conv or _fingerprint(self._abs(i["scope"]["path"])) != i["fp"]:
            return "stale"
        return "active"

    def list(self, conv: str) -> list[dict]:
        with self._lock:
            d = self._load()
            return [{k: v for k, v in i.items() if k != "fp"} for i in d["items"]
                    if i["conv"] == conv and self._state(i, conv) == "active"]

    def invalidate_other(self, conv: str) -> int:
        """Cambio de tarea: las propuestas de otras conversaciones dejan de existir."""
        with self._lock:
            d = self._load()
            antes = len(d["items"])
            d["items"] = [i for i in d["items"] if i["conv"] == conv]
            self._save(d)
            return antes - len(d["items"])

    def _outcome(self, d: dict, item: dict, outcome: str) -> None:
        d.setdefault("outcomes", []).append({"trigger": item["trigger"], "outcome": outcome, "t": round(self.clock(), 3)})

    def _sweep_expired(self, d: dict) -> None:
        """Lo que caduca sin respuesta cuenta como «ignorada» (el silencio nunca es aceptar)."""
        vivos = []
        for i in d["items"]:
            if self.clock() > i["expires_at"]:
                self._outcome(d, i, "ignored")
            else:
                vivos.append(i)
        d["items"] = vivos

    def dismiss(self, pid: str) -> None:
        with self._lock:
            d = self._load()
            for i in d["items"]:
                if i["id"] == pid:
                    self._outcome(d, i, "rejected")
            d["items"] = [i for i in d["items"] if i["id"] != pid]
            self._save(d)

    def postpone(self, pid: str, minutes: int = 60) -> dict:
        """NEW-71: «más tarde». Se registra como pospuesta y la propuesta vuelve a caducar más tarde; no ejecuta nada."""
        if not isinstance(minutes, int) or not 1 <= minutes <= 24 * 60:
            raise NextStepError("err.invalid_request")
        with self._lock:
            d = self._load()
            i = next((x for x in d["items"] if x["id"] == pid), None)
            if i is None:
                raise NextStepError("err.next_step_missing", 404)
            self._outcome(d, i, "postponed")
            i["expires_at"] = round(self.clock() + minutes * 60, 3)
            self._save(d)
            return {"ok": True, "executed": False, "expires_at": i["expires_at"]}

    def outcomes(self) -> dict:
        """Recuento por disparador (solo cifras)."""
        with self._lock:
            d = self._load()
            self._sweep_expired(d)
            self._save(d)
            out: dict = {}
            for o in d["outcomes"]:
                c = out.setdefault(o["trigger"], {"accepted": 0, "rejected": 0, "ignored": 0, "postponed": 0})
                c[o["outcome"]] = c.get(o["outcome"], 0) + 1
            return out

    def rule_proposals(self) -> list[dict]:
        """NEW-71: reglas de silencio PROPUESTAS (no aplicadas) para disparadores que el usuario rechaza o ignora. Aplicarla es un
        cambio de preferencias normal (set_prefs con `mute`), versionado y reversible; una regla solo silencia, nunca ejecuta."""
        with self._lock:
            d = self._load()
            self._sweep_expired(d)
            self._save(d)
            props = []
            for trig in sorted(TRIGGERS):
                ult = [o["outcome"] for o in d["outcomes"] if o["trigger"] == trig][-RULE_WINDOW:]
                neg = sum(1 for o in ult if o in ("rejected", "ignored"))
                if neg >= RULE_MIN_NEGATIVE and "accepted" not in ult[-3:] and trig not in d["prefs"]["muted"]:
                    props.append({"trigger": trig, "evidence": {"last": len(ult), "rejected_or_ignored": neg},
                                  "rule": {"mute": {"trigger": trig, "minutes": RULE_MUTE_DAYS * 24 * 60}},
                                  "applied": False, "executes": False})
            return props

    def revert_prefs(self, version: int) -> dict:
        """Vuelve a una versión anterior de las reglas (la actual también queda en el historial)."""
        with self._lock:
            d = self._load()
            old = next((h for h in d["history"] if h["version"] == version), None)
            if old is None:
                raise NextStepError("err.not_found", 404)
            d["history"].append({"version": d["version"], "prefs": json.loads(json.dumps(d["prefs"])), "t": round(self.clock(), 3)})
            d["version"] += 1
            d["prefs"] = {**DEFAULT_PREFS, **old["prefs"]}
            self._save(d)
            return {"version": d["version"], "prefs": d["prefs"]}

    def accept(self, pid: str, conv: str) -> dict:
        """No ejecuta: valida que siga vigente y devuelve la operación con los argumentos actuales, pendiente de autorización."""
        with self._lock:
            d = self._load()
            i = next((x for x in d["items"] if x["id"] == pid), None)
            if i is None:
                raise NextStepError("err.next_step_missing", 404)
            st = self._state(i, conv)
            if st == "active":
                self._outcome(d, i, "accepted")
            d["items"] = [x for x in d["items"] if x["id"] != pid]          # se consume: no se puede reaceptar
            self._save(d)
            if st != "active":
                raise NextStepError("err.next_step_stale", 409)
            return {"operation": i["operation"], "requires_authorization": True, "executed": False}

    def prefs(self) -> dict:
        return self._load()["prefs"]

    def set_prefs(self, patch: dict) -> dict:
        with self._lock:
            d = self._load()
            d["history"].append({"version": d["version"], "prefs": json.loads(json.dumps(d["prefs"])), "t": round(self.clock(), 3)})
            d["version"] += 1                                               # NEW-71: reglas versionadas y reversibles
            p = d["prefs"]
            if "enabled" in patch:
                p["enabled"] = bool(patch["enabled"])
            if "per_hour" in patch:
                try:
                    p["per_hour"] = max(0, min(int(patch["per_hour"]), 20))
                except (TypeError, ValueError):
                    raise NextStepError("err.invalid_request") from None
            if "quiet" in patch:
                q = patch["quiet"]
                if q is None:
                    p["quiet"] = None
                elif isinstance(q, list) and len(q) == 2 and all(isinstance(x, int) and 0 <= x <= 23 for x in q):
                    p["quiet"] = q
                else:
                    raise NextStepError("err.invalid_request")
            if isinstance(patch.get("mute"), dict):
                m = patch["mute"]
                trig = m.get("trigger")
                if trig not in TRIGGERS:
                    raise NextStepError("err.invalid_request")
                mins = m.get("minutes")
                if mins is None:
                    p["muted"][trig] = 0                                    # para siempre
                elif isinstance(mins, int) and mins > 0:
                    p["muted"][trig] = round(self.clock() + mins * 60, 3)
                elif mins == -1:
                    p["muted"].pop(trig, None)                              # quitar silencio
                else:
                    raise NextStepError("err.invalid_request")
            self._save(d)
            return p


_STORE: NextSteps | None = None


def store() -> NextSteps:
    global _STORE
    if _STORE is None:
        from app.platform_support import paths
        _STORE = NextSteps(paths.data_dir() / "next_steps.json")
    return _STORE


def _conv_actual() -> str:
    from app.security import permissions as P
    st = P.current_session()
    if st is None:
        return ""
    return next((k for k, v in P._SESSIONS.items() if v is st), "")    # incógnito no está en _SESSIONS → ""


async def _hook(payload: dict) -> dict:
    try:
        store().observe(payload.get("tool") or "", payload.get("args") or {}, payload.get("result"), _conv_actual())
    except Exception:                                                     # noqa: BLE001 — telemetría: nunca rompe el turno
        pass
    return {"action": "allow"}


def install(engine=None) -> None:
    """Registra el disparador en el hook `post_tool` del motor interno (tipo telemetría: solo observa, nunca bloquea)."""
    from app.core.hooks import ENGINE
    tools = set().union(*(t for t, _, _ in TRIGGERS.values()))
    (engine or ENGINE).register("next-step", "post_tool", _hook, kind="telemetry", priority=950, tools=tools)
