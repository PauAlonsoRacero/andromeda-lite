"""meter.py — medición real de contexto (§4.3-1) y estimador calibrado.

Por petición se guardan prompt_eval_count, eval_count, num_ctx efectivo y tiempos (los que Ollama
devuelve en la respuesta final). El estimador caracteres→tokens se calibra con esas muestras por
idioma. Límite honesto: Ollama da UN número por petición (el prompt entero), así que se calibra el
ratio global por idioma; no se puede calibrar por tipo de contenido (código/JSON) sin medir cada capa
por separado.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.db import open_db
from app.data.migration_runner import Migration, run_migrations

DEFAULT_CHARS_PER_TOKEN = 4.0          # el valor que ya usaba compaction.py; se corrige con muestras
EMA_ALPHA = 0.2
MIN_CHARS_FOR_SAMPLE = 200              # prompts muy cortos dan ratios ruidosos (plantillas del modelo)
MIN_RATIO, MAX_RATIO = 1.2, 8.0          # caracteres por token creíbles (chino ≈1,5; inglés ≈4; código ≈3). Fuera de aquí la muestra está mal medida
_ES_HINT = re.compile(r"[áéíóúñ¿¡]|\b(el|la|los|las|que|de|un|una|por|para|con|es|en)\b", re.I)


_LANG_CACHE: dict[str, str] = {}
_LANG_CACHE_MAX_LEN = 4000              # solo se memorizan textos cortos (mensajes): un prompt enorme no se queda retenido
_LANG_CACHE_MAX = 4096


def _detect_lang(text: str) -> str:
    hits = len(_ES_HINT.findall(text or ""))
    return "es" if hits >= max(2, len(text or "") // 80) else "en"


def detect_lang(text: str) -> str:
    """PERF-ARCH: memoizada por texto. Cada turno re-estima todo el historial (`ContextMeter.estimate` por mensaje): en 15 turnos eran
    ~4 800 pasadas de la expresión regular sobre los MISMOS mensajes. Resultado idéntico al cálculo directo."""
    if not text or len(text) > _LANG_CACHE_MAX_LEN:
        return _detect_lang(text)
    r = _LANG_CACHE.get(text)
    if r is None:
        if len(_LANG_CACHE) >= _LANG_CACHE_MAX:
            _LANG_CACHE.clear()                         # vaciado simple: acotado y sin bloqueos (dict.get/set son atómicos)
        r = _LANG_CACHE[text] = _detect_lang(text)
    return r


def _m1(conn) -> None:
    conn.execute("""CREATE TABLE usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model TEXT, num_ctx INTEGER,
        prompt_eval_count INTEGER, eval_count INTEGER, prompt_chars INTEGER, lang TEXT,
        total_ms REAL, load_ms REAL, prompt_eval_ms REAL, eval_ms REAL, truncated INTEGER, cached_hint INTEGER)""")
    conn.execute("CREATE INDEX usage_model ON usage(model, ts)")
    conn.execute("CREATE TABLE calibration(lang TEXT PRIMARY KEY, chars_per_token REAL NOT NULL, samples INTEGER NOT NULL)")


def _m2(conn) -> None:
    """HAR-A09: ratio car/token por MODELO (y idioma) y error de estimación medido antes de cada corrección."""
    conn.execute("""CREATE TABLE calibration_model(model TEXT NOT NULL, lang TEXT NOT NULL, chars_per_token REAL NOT NULL,
        samples INTEGER NOT NULL, rel_err REAL, PRIMARY KEY(model, lang))""")


METER_MIGRATIONS = [Migration(1, "uso de contexto", _m1), Migration(2, "calibración por modelo (HAR-A09)", _m2)]
MIN_MODEL_SAMPLES = 3                   # por debajo se usa el ratio del idioma: 1-2 muestras de un modelo son ruido


def truncation_suspected(prompt_eval_count: int | None, num_ctx: int | None, margin: int | None = None) -> bool:
    """F31: si el prompt evaluado llega al tope de la ventana, es probable que Ollama lo haya truncado."""
    if not prompt_eval_count or not num_ctx:
        return False
    m = margin if margin is not None else max(32, int(num_ctx * 0.02))
    return prompt_eval_count >= num_ctx - m


@dataclass
class Usage:
    model: str
    num_ctx: int
    prompt_eval_count: int
    eval_count: int
    prompt_chars: int
    lang: str
    total_ms: float = 0.0
    load_ms: float = 0.0
    prompt_eval_ms: float = 0.0
    eval_ms: float = 0.0

    @property
    def truncated(self) -> bool:
        return truncation_suspected(self.prompt_eval_count, self.num_ctx)

    @property
    def reloaded(self) -> bool:
        """load_duration alto indica que el modelo se (re)cargó: p. ej. al cambiar num_ctx."""
        return self.load_ms > 1000


def usage_from_ollama(model: str, num_ctx: int, prompt_chars: int, lang: str, resp: dict) -> Usage | None:
    """Extrae las métricas del último fragmento / respuesta de Ollama. None si no vienen."""
    if "prompt_eval_count" not in resp and "eval_count" not in resp:
        return None
    ns = lambda k: float(resp.get(k) or 0) / 1e6          # noqa: E731
    return Usage(model, num_ctx, int(resp.get("prompt_eval_count") or 0), int(resp.get("eval_count") or 0),
                 prompt_chars, lang, ns("total_duration"), ns("load_duration"), ns("prompt_eval_duration"),
                 ns("eval_duration"))


class ContextMeter:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        res = run_migrations(self.db_path, METER_MIGRATIONS, backup_root=self.db_path.parent / "backups")
        self.ok = res.ok
        self._ratios: dict[str, tuple[float, int]] = {}
        self._model_ratios: dict[tuple[str, str], tuple[float, int, float | None]] = {}     # HAR-A09: (modelo, idioma) → (ratio, n, error rel.)
        if self.ok:
            c = open_db(self.db_path)
            try:
                for lang, r, n in c.execute("SELECT lang, chars_per_token, samples FROM calibration"):
                    if MIN_RATIO <= r <= MAX_RATIO:       # una calibración absurda de una versión anterior (p. ej. 0,4) se descarta
                        self._ratios[lang] = (r, n)
                for model, lang, r, n, err in c.execute("SELECT model, lang, chars_per_token, samples, rel_err FROM calibration_model"):
                    if MIN_RATIO <= r <= MAX_RATIO:
                        self._model_ratios[(model, lang)] = (r, n, err)
            finally:
                c.close()

    # ── estimador ───────────────────────────────────────────────────────────
    def chars_per_token(self, lang: str, model: str | None = None) -> float:
        """HAR-A09: con `model` y al menos MIN_MODEL_SAMPLES muestras de ese modelo, su ratio medido; si no, el del idioma."""
        if model:
            m = self._model_ratios.get((model, lang))
            if m is not None and m[1] >= MIN_MODEL_SAMPLES:
                return m[0]
        return self._ratios.get(lang, (DEFAULT_CHARS_PER_TOKEN, 0))[0]

    def estimate_length(self, chars: int, model: str | None = None) -> int:
        """Estimación por longitud equivalente a medir un relleno neutro, sin materializarlo."""
        return max(1, round(chars / self.chars_per_token("en", model))) if chars else 0

    def estimate(self, text: str, lang: str | None = None, model: str | None = None) -> int:
        if not text:
            return 0
        return max(1, round(len(text) / self.chars_per_token(lang or detect_lang(text), model)))

    # ── registro ────────────────────────────────────────────────────────────
    def record(self, u: Usage) -> None:
        if not self.ok:
            return
        with self._lock:
            c = open_db(self.db_path)
            try:
                c.execute("INSERT INTO usage(ts,model,num_ctx,prompt_eval_count,eval_count,prompt_chars,lang,total_ms,"
                          "load_ms,prompt_eval_ms,eval_ms,truncated,cached_hint) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (time.time(), u.model, u.num_ctx, u.prompt_eval_count, u.eval_count, u.prompt_chars, u.lang,
                           u.total_ms, u.load_ms, u.prompt_eval_ms, u.eval_ms, int(u.truncated), 0))
                # calibrar solo si el ratio es creíble: sin truncado y con prompt suficientemente largo
                obs = u.prompt_chars / u.prompt_eval_count if u.prompt_eval_count > 0 else 0.0
                # Solo muestras creíbles: sin truncado, prompt largo y un ratio dentro de lo razonable. Con herramientas nativas el
                # recuento de Ollama incluye los esquemas (miles de tokens) y con la caché de prefijo solo cuenta lo nuevo: sin este
                # filtro la primera muestra fijaba un ratio de 0,4 car/token y TODO se estimaba ×10 (esquemas «de 43 080 tokens»).
                if u.prompt_chars >= MIN_CHARS_FOR_SAMPLE and not u.truncated and MIN_RATIO <= obs <= MAX_RATIO:
                    ratio_previo = self.chars_per_token(u.lang, u.model or None)    # HAR-A09: lo que se habría estimado
                    prev, n = self._ratios.get(u.lang, (DEFAULT_CHARS_PER_TOKEN, 0))
                    nuevo = obs if n == 0 else (1 - EMA_ALPHA) * prev + EMA_ALPHA * obs
                    self._ratios[u.lang] = (nuevo, n + 1)
                    c.execute("INSERT INTO calibration(lang,chars_per_token,samples) VALUES(?,?,?) "
                              "ON CONFLICT(lang) DO UPDATE SET chars_per_token=excluded.chars_per_token, samples=excluded.samples",
                              (u.lang, nuevo, n + 1))
                    if u.model:                       # HAR-A09: mismo filtro, por modelo; el error se mide ANTES de corregir
                        estimado = u.prompt_chars / ratio_previo
                        err = abs(estimado - u.prompt_eval_count) / u.prompt_eval_count
                        pr, pn, perr = self._model_ratios.get((u.model, u.lang), (obs, 0, None))
                        mr = obs if pn == 0 else (1 - EMA_ALPHA) * pr + EMA_ALPHA * obs
                        merr = err if perr is None else (1 - EMA_ALPHA) * perr + EMA_ALPHA * err
                        self._model_ratios[(u.model, u.lang)] = (mr, pn + 1, merr)
                        c.execute("INSERT INTO calibration_model(model,lang,chars_per_token,samples,rel_err) VALUES(?,?,?,?,?) "
                                  "ON CONFLICT(model,lang) DO UPDATE SET chars_per_token=excluded.chars_per_token, "
                                  "samples=excluded.samples, rel_err=excluded.rel_err", (u.model, u.lang, mr, pn + 1, merr))
                c.commit()
            finally:
                c.close()

    def recent(self, limit: int = 50, model: str | None = None) -> list[dict]:
        c = open_db(self.db_path)
        try:
            q = "SELECT ts,model,num_ctx,prompt_eval_count,eval_count,prompt_chars,lang,total_ms,load_ms,prompt_eval_ms,eval_ms,truncated FROM usage "
            args: tuple = ()
            if model:
                q, args = q + "WHERE model=? ", (model,)
            cols = ("ts", "model", "num_ctx", "prompt_eval_count", "eval_count", "prompt_chars", "lang", "total_ms",
                    "load_ms", "prompt_eval_ms", "eval_ms", "truncated")
            return [dict(zip(cols, r, strict=True)) for r in c.execute(q + "ORDER BY id DESC LIMIT ?", (*args, limit))]
        finally:
            c.close()

    def calibration(self) -> dict:
        return {k: {"chars_per_token": round(v[0], 3), "samples": v[1]} for k, v in self._ratios.items()}

    def model_calibration(self, model: str | None = None) -> list[dict]:
        """HAR-A09: ratio y error relativo medio (EMA) de la estimación por modelo e idioma; `active` = ya se usa (≥ MIN_MODEL_SAMPLES)."""
        return [{"model": m, "lang": lang, "chars_per_token": round(r, 3), "samples": n,
                 "rel_err": None if e is None else round(e, 4), "active": n >= MIN_MODEL_SAMPLES}
                for (m, lang), (r, n, e) in sorted(self._model_ratios.items()) if model is None or m == model]
