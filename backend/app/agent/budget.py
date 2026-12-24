"""budget.py — presupuestos del bucle y detector escalonado de repeticiones (Fase 1.4).

TODOS los umbrales son HIPÓTESIS (maestro 1.4: «calibrar con 1.1»): están aquí, en un solo sitio, y se pueden cambiar por
variable de entorno o por parámetro. Nada de esto envía nada a ninguna parte.

  pasos       15 en chat / 25 en Code (`ANDROMEDA_MAX_STEPS_CHAT` / `ANDROMEDA_MAX_STEPS_CODE`)
  herramienta 60 s por llamada (`ANDROMEDA_TOOL_TIMEOUT`; 0 = sin límite)
  repetición  2/3/3/6: la MISMA llamada con los MISMOS argumentos avisa a la 2.ª y para a la 3.ª;
              la MISMA herramienta fallando seguida (con cualquier argumento) avisa a la 3.ª y para a la 6.ª.
  sin progreso 2/4 (NOPROG, 30-nov): rondas SEGUIDAS en las que ningún resultado es nuevo (todos idénticos a uno ya visto en la
              tarea) y no se escribió nada: avisa a la 2.ª y para a la 4.ª (`ANDROMEDA_NOPROG_WARN` / `ANDROMEDA_NOPROG_STOP`;
              0 en STOP = apagado). Cubre lo que la repetición exacta no ve: variar los argumentos («foo», «Foo», «foo()») y
              recibir siempre «Sin resultados» o el mismo contenido.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

DEFAULT_STEPS = {"chat": 15, "code": 25}
DEFAULT_TOOL_TIMEOUT = 60.0
REPEAT_WARN, REPEAT_STOP, FAIL_WARN, FAIL_STOP = 2, 3, 3, 6
OVERWRITE_WARN, OVERWRITE_STOP = 3, 5    # hipótesis (pruebas reales 08/12/2026: phi3.5 reescribió el mismo archivo 22 veces); ver `observe_call`
NOPROG_WARN, NOPROG_STOP = 2, 4          # hipótesis (sin calibrar con modelos reales); ver `RepetitionDetector.observe_round`
_NOPROG_CHARS = 4000


def _env_num(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "").strip())
        return v if v >= 0 else default
    except ValueError:
        return default


# HAR-A01: perfil por MODO (rondas, tokens y tiempo en un solo sitio). Chat y Code conservan sus valores de siempre (15/25 rondas,
# 400 000 tokens y 30 min, los de routes/agent.py); Studio es nuevo y HIPÓTESIS (a medir con HAR-05 / HAR-A11, no medido).
# Al llegar a cualquiera de los tres límites el bucle para con el motivo y el estado para «Continuar» (continuation.py).
MODE_PROFILES = {
    "chat": {"rounds": 15, "tokens": 400_000, "seconds": 1800.0},
    "code": {"rounds": 25, "tokens": 400_000, "seconds": 1800.0},
    "studio": {"rounds": 20, "tokens": 400_000, "seconds": 1800.0},      # hipótesis
}
DEFAULT_STEPS["studio"] = MODE_PROFILES["studio"]["rounds"]


def _kind(kind: str) -> str:
    return kind if kind in MODE_PROFILES else "chat"


def max_steps(kind: str = "chat") -> int:
    kind = _kind(kind)
    return max(1, int(_env_num(f"ANDROMEDA_MAX_STEPS_{kind.upper()}", DEFAULT_STEPS[kind])))


def mode_profile(kind: str = "chat") -> dict:
    """{kind, rounds, tokens, seconds} del modo, con `ANDROMEDA_MAX_STEPS_<MODO>`, `_MAX_TOKENS_<MODO>`, `_MAX_SECONDS_<MODO>`."""
    kind = _kind(kind)
    base = MODE_PROFILES[kind]
    tokens = int(_env_num(f"ANDROMEDA_MAX_TOKENS_{kind.upper()}", base["tokens"])) or base["tokens"]
    seconds = _env_num(f"ANDROMEDA_MAX_SECONDS_{kind.upper()}", base["seconds"]) or base["seconds"]
    return {"kind": kind, "rounds": max_steps(kind), "tokens": tokens, "seconds": seconds}


# ── 15.3 · esfuerzo escalado por tarea ─────────────────────────────────────────────────────────────────────────────────────
# Clasificación BARATA y DETERMINISTA (sin modelo). Los niveles y rondas son HIPÓTESIS (simple 4 · normal 12 · largo = tope del modo);
# apagado por defecto (`ANDROMEDA_SCALED_EFFORT=1` lo activa) hasta medirlo con modelos reales: la puerta es menos tareas cortadas y
# menos pasos desperdiciados SIN bajar el éxito. Si se agota, ya existe «continuar» en la interfaz.
import re as _re

EFFORT_ROUNDS = {"simple": 4, "normal": 12}
_ACTION = _re.compile(r"\b(refactor\w*|implement\w*|crea\w*|crear|migra\w*|reescrib\w*|reescrit\w*|arregl\w*|corrig\w*|a[ñn]ad\w*|"
                      r"gener\w*|convert\w*|elimin\w*|renombr\w*|actualiz\w*|integr\w*|document\w*|test\w*|prueb\w*|"
                      r"build|fix|add|write|rewrite|update|remove|rename|create|migrate)\b", _re.I)
_FILES = _re.compile(r"(?:[\w./\-]+\.(?:py|js|jsx|ts|tsx|json|ya?ml|md|toml|css|html|sql|sh|rs|go|java|c|cpp|h)\b)")
_ITEMS = _re.compile(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+\S")


def classify_effort(prompt: str, *, plan_mode: bool = False, folder: bool = False) -> str:
    """'simple' | 'normal' | 'largo'. Puntos: longitud, verbos de acción, archivos mencionados, enumeraciones, modo Code/Plan."""
    p = prompt or ""
    words = len(p.split())
    pts = words // 60
    pts += min(2, len(_ACTION.findall(p)))
    pts += min(3, len(set(_FILES.findall(p))))
    pts += min(2, len(_ITEMS.findall(p)) // 3)
    if plan_mode:
        pts += 1
    from app.providers.multistep import signals as _ms                # 15-dic: varios datos/condiciones/pasos → más rondas (corto no es simple)
    pts += min(3, _ms(p) // 2)
    if folder:
        pts += 1
    if re.search(r"\b(todo(s)? el|todos los|en todo el proyecto|toda la|whole|entire|across the)\b", p, re.I):
        pts += 2
    if pts <= 1:
        return "simple"
    return "normal" if pts <= 4 else "largo"


def effort_steps(prompt: str, kind: str = "chat", *, plan_mode: bool = False) -> int:
    """Rondas iniciales. Sin la variable activa (por defecto), idéntico a `max_steps` de siempre."""
    base = max_steps(kind)
    if os.environ.get("ANDROMEDA_SCALED_EFFORT", "").strip().lower() not in ("1", "true", "yes", "on"):
        return base
    lvl = classify_effort(prompt, plan_mode=plan_mode, folder=(kind == "code"))
    return base if lvl == "largo" else min(base, EFFORT_ROUNDS[lvl])


def tool_timeout() -> float | None:
    v = _env_num("ANDROMEDA_TOOL_TIMEOUT", DEFAULT_TOOL_TIMEOUT)
    return v or None


def call_signature(name: str, args: dict | None) -> str:
    return f"{name}:{json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)}"


@dataclass
class RepetitionDetector:
    repeat_warn: int = REPEAT_WARN
    repeat_stop: int = REPEAT_STOP
    fail_warn: int = FAIL_WARN
    fail_stop: int = FAIL_STOP
    _seen: dict = field(default_factory=dict)
    _fails: dict = field(default_factory=dict)
    _mut_sig: str = ""
    _mut_run: int = 0
    noprog_warn: int = field(default_factory=lambda: int(_env_num("ANDROMEDA_NOPROG_WARN", NOPROG_WARN)))
    noprog_stop: int = field(default_factory=lambda: int(_env_num("ANDROMEDA_NOPROG_STOP", NOPROG_STOP)))
    _outs: set = field(default_factory=set)
    _stale: int = 0
    _round_mut: bool = False
    ow_warn: int = field(default_factory=lambda: int(_env_num("ANDROMEDA_OVERWRITE_WARN", OVERWRITE_WARN)))
    ow_stop: int = field(default_factory=lambda: int(_env_num("ANDROMEDA_OVERWRITE_STOP", OVERWRITE_STOP)))
    _ow_target: str = ""
    _ow_run: int = 0
    last_kind: str = "repeat"

    def observe_call(self, name: str, args: dict | None, mutating: bool = False) -> str:
        """Antes de ejecutar: «ok» | «warn» | «stop» según cuántas veces va ya esta misma llamada.
        AUDIT-TC-03: una llamada que ESCRIBE limpiaba la cuenta (note_change) y por eso la MISMA escritura idéntica repetida
        nunca se detectaba (phi3.5, 26-nov: `bucle_rondas` hasta el tope). Con `mutating` se cuentan las escrituras idénticas
        SEGUIDAS (sin otra escritura distinta en medio): «tests → editar → tests» sigue siendo legítimo."""
        sig = call_signature(name, args)
        if mutating:
            self._round_mut = True
            self._mut_run = self._mut_run + 1 if sig == self._mut_sig else 1
            self._mut_sig = sig
            n = self._mut_run
        else:
            self._seen[sig] = n = self._seen.get(sig, 0) + 1
        nivel = "stop" if n >= self.repeat_stop else "warn" if n >= self.repeat_warn else "ok"
        self.last_kind = "repeat"
        ow = self._observe_overwrite(name, args)
        if ow != "ok" and (nivel == "ok" or (ow == "stop" and nivel == "warn")):
            nivel, self.last_kind = ow, "overwrite"
        return nivel

    @staticmethod
    def _norm_target(args: dict | None) -> str:
        """Destino de una escritura, comparable entre «NOTAS.md», «notas.md» y la ruta absoluta (macOS no distingue mayúsculas)."""
        p = str((args or {}).get("path") or (args or {}).get("file_path") or "").strip()
        return p.replace("\\", "/").lstrip("./").lower()

    @staticmethod
    def _same_target(a: str, b: str) -> bool:
        """Misma ruta, o una relativa y la absoluta que la contiene («notas.md» y «/…/proyecto/notas.md»). Dos «__init__.py» de
        carpetas distintas NO son el mismo destino (crear muchos archivos del mismo nombre es legítimo)."""
        return bool(a and b) and (a == b or a.endswith("/" + b) or b.endswith("/" + a))

    def _observe_overwrite(self, name: str, args: dict | None) -> str:
        """Pruebas reales (08/12/2026): phi3.5 llamó 22 veces seguidas a write_file sobre el MISMO archivo cambiando el contenido
        (copiaba la telemetría del resultado como argumentos), así que la repetición exacta nunca saltó. Aquí se cuentan las
        reescrituras COMPLETAS (write_file) del mismo destino SEGUIDAS, sin ninguna otra llamada en medio: avisa a la 3.ª, para a la
        5.ª (`ANDROMEDA_OVERWRITE_WARN/STOP`; STOP 0 = apagado). Escribir, leer/probar y volver a escribir sigue siendo legítimo."""
        if name != "write_file":
            self._ow_target, self._ow_run = "", 0
            return "ok"
        tgt = self._norm_target(args)
        self._ow_run = self._ow_run + 1 if self._same_target(tgt, self._ow_target) else 1
        self._ow_target = max(tgt, self._ow_target, key=len) if self._ow_run > 1 else tgt
        if self.ow_stop <= 0 or not tgt:
            return "ok"
        return "stop" if self._ow_run >= self.ow_stop else "warn" if self.ow_warn and self._ow_run >= self.ow_warn else "ok"

    def note_change(self) -> None:
        """Se ejecutó algo que escribe: repetir una lectura ya puede dar otro resultado, así que deja de contar como repetición."""
        self._seen.clear()

    def forgive(self, name: str | None = None) -> None:
        """Tras UNA replanificación (15.1): las cuentas empiezan de cero para dar una oportunidad real al nuevo enfoque."""
        self._seen.clear()
        self._mut_sig, self._mut_run = "", 0
        self._ow_target, self._ow_run = "", 0
        self._stale = 0
        if name:
            self._fails[name] = 0

    def observe_result(self, name: str, ok: bool) -> str:
        """Tras ejecutar: fallos SEGUIDOS de la misma herramienta (un acierto reinicia la cuenta)."""
        if ok:
            self._fails[name] = 0
            return "ok"
        self._fails[name] = n = self._fails.get(name, 0) + 1
        return "stop" if n >= self.fail_stop else "warn" if n >= self.fail_warn else "ok"


    def observe_round(self, results: list[tuple[str, str]]) -> str:
        """NOPROG: tras ejecutar una ronda. «ok» | «warn» | «stop» según cuántas rondas SEGUIDAS no aportaron nada nuevo.

        Una ronda aporta si algún resultado (nombre + texto, espacios normalizados, primeros 4000 caracteres) no se había visto
        antes en la tarea, o si se ejecutó algo que escribe. Comparación EXACTA: un sondeo cuyo texto cambia (tiempo, progreso)
        cuenta como nuevo. Solo se guardan huellas, no el contenido."""
        import hashlib
        mut, self._round_mut = self._round_mut, False
        if not results or self.noprog_stop <= 0:
            return "ok"
        nuevo = mut
        for name, out in results:
            h = hashlib.sha256(f"{name}\x00{' '.join(str(out).split())[:_NOPROG_CHARS]}".encode("utf-8", "replace")).hexdigest()
            if h not in self._outs:
                self._outs.add(h)
                nuevo = True
        self._stale = 0 if nuevo else self._stale + 1
        if self._stale >= self.noprog_stop:
            return "stop"
        return "warn" if self.noprog_warn and self._stale >= self.noprog_warn else "ok"


WARN_NO_PROGRESS = ("AVISO: llevas {n} rondas seguidas sin obtener nada nuevo (los resultados repiten lo que ya tenías). No sigas "
                    "probando variantes: responde con lo que ya sabes o di al usuario qué te falta.")
WARN_REPEAT = ("AVISO: ya has hecho exactamente esta llamada con los mismos argumentos y el resultado no cambia. "
               "Cambia de enfoque o responde con lo que ya tienes.")
WARN_OVERWRITE = ("AVISO: llevas varias reescrituras seguidas del mismo archivo con contenido distinto. Una sola escritura basta: el "
                  "resultado ya confirma que se guardó. No copies sumas, tamaños ni otros datos del resultado como argumentos. "
                  "Termina con un resumen de lo que has hecho.")
WARN_FAIL = ("AVISO: «{name}» lleva {n} fallos seguidos. Revisa el error, prueba otra herramienta u otros argumentos, "
             "o dile al usuario qué te bloquea.")
