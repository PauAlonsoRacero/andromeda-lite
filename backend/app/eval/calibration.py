"""eval/calibration.py — DC-03: calibración por despliegue de las probabilidades de `core.decide` (Adenda 4, D1).

Escalado de temperatura (un único parámetro T>0) ajustado por MÍNIMA log-verosimilitud negativa (NLL) con la stdlib
(búsqueda de sección áurea sobre β=1/T; la NLL es convexa en β). Se ajusta con la partición «calibracion» y se EVALÚA en la
partición «test» (banco con particiones): sin ambas no se acepta ("evaluar antes de integrar").

  · La temperatura se guarda junto al hash de (modelo, cuantización, prompt, etiquetas) = `decide.hash_calibracion`. Cualquier
    cambio de hash invalida la calibración y `decide` vuelve a «sin calibrar» (calibrada=False).
  · Se informa ECE, pero NO es el único criterio (se acepta por NLL en test; el ECE solo avisa si empeora).
  · La temperatura nunca cambia la opción elegida (argmax invariante para T>0).
  · Experimental: nada se calibra sola; `CalibrationStore` es un fichero JSON en el directorio de datos; borrarlo o `revocar()` revierte.
"""
from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from app.core import decide as D

T_MIN, T_MAX = 0.05, 20.0
MIN_CAL, MIN_TEST = 30, 20
PARTICIONES = ("calibracion", "test")


@dataclass(frozen=True)
class Muestra:
    logprobs: dict[str, float]       # etiqueta → logprob (las de `decide.etiquetas(n)`)
    verdadera: str                   # etiqueta correcta
    particion: str = "calibracion"


def _probs(lp: dict[str, float], labels: list[str], t: float) -> list[float]:
    return D.softmax([lp[x] for x in labels], t)


def nll(muestras: list[Muestra], labels: list[str], t: float) -> float:
    if not muestras:
        return float("nan")
    tot = 0.0
    for m in muestras:
        p = _probs(m.logprobs, labels, t)[labels.index(m.verdadera)]
        tot += -math.log(max(p, 1e-12))
    return tot / len(muestras)


def brier(muestras: list[Muestra], labels: list[str], t: float) -> float:
    if not muestras:
        return float("nan")
    tot = 0.0
    for m in muestras:
        p = _probs(m.logprobs, labels, t)
        tot += sum((p[i] - (1.0 if labels[i] == m.verdadera else 0.0)) ** 2 for i in range(len(labels)))
    return tot / len(muestras)


def ece(muestras: list[Muestra], labels: list[str], t: float, bins: int = 10) -> float:
    """Error de calibración esperado (confianza = prob. máxima). Es un diagnóstico, no un criterio único."""
    if not muestras:
        return float("nan")
    cub = [[0, 0.0, 0.0] for _ in range(bins)]          # n, suma confianza, aciertos
    for m in muestras:
        p = _probs(m.logprobs, labels, t)
        i = max(range(len(p)), key=lambda k: (p[k], -k))
        b = min(int(p[i] * bins), bins - 1)
        cub[b][0] += 1
        cub[b][1] += p[i]
        cub[b][2] += 1.0 if labels[i] == m.verdadera else 0.0
    n = len(muestras)
    return sum(abs(c[1] - c[2]) * 1.0 for c in cub if c[0]) / n


def exactitud(muestras: list[Muestra], labels: list[str]) -> float:
    if not muestras:
        return float("nan")
    ok = sum(1 for m in muestras if max(labels, key=lambda x: (m.logprobs[x], -labels.index(x))) == m.verdadera)
    return ok / len(muestras)


def ajustar_temperatura(muestras: list[Muestra], labels: list[str], iteraciones: int = 80) -> float:
    """T que minimiza la NLL (sección áurea sobre β=1/T en [1/T_MAX, 1/T_MIN]). Determinista."""
    if not muestras:
        return 1.0
    lo, hi = 1.0 / T_MAX, 1.0 / T_MIN
    g = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - g * (b - a), a + g * (b - a)
    fc, fd = nll(muestras, labels, 1.0 / c), nll(muestras, labels, 1.0 / d)
    for _ in range(iteraciones):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - g * (b - a)
            fc = nll(muestras, labels, 1.0 / c)
        else:
            a, c, fc = c, d, fd
            d = a + g * (b - a)
            fd = nll(muestras, labels, 1.0 / d)
    return 1.0 / ((a + b) / 2)


def evaluar(muestras: list[Muestra], labels: list[str], *, model: str, quant: str,
            min_cal: int = MIN_CAL, min_test: int = MIN_TEST, pregunta: str | None = None) -> dict:
    """Ajusta en «calibracion», mide en «test» y devuelve el registro (aceptada=True solo si la NLL en test mejora)."""
    validas = [m for m in muestras if set(labels) <= set(m.logprobs) and m.verdadera in labels and m.particion in PARTICIONES]
    cal = [m for m in validas if m.particion == "calibracion"]
    tst = [m for m in validas if m.particion == "test"]
    rec = {"hash": D.hash_calibracion(model, quant, labels, pregunta), "pregunta": pregunta, "modelo": model, "cuantizacion": quant, "etiquetas": list(labels),
           "n_calibracion": len(cal), "n_test": len(tst), "descartadas": len(muestras) - len(validas), "temperatura": 1.0,
           "aceptada": False, "motivo": "", "creada": round(time.time(), 3), "marca": "sin calibrar"}
    if len(cal) < min_cal or len(tst) < min_test:
        rec["motivo"] = f"muestra insuficiente (calibración {len(cal)}/{min_cal}, test {len(tst)}/{min_test}): sin calibrar"
        return rec
    t = ajustar_temperatura(cal, labels)
    rec.update(temperatura=round(t, 6),
               nll_test_antes=nll(tst, labels, 1.0), nll_test_despues=nll(tst, labels, t),
               ece_test_antes=ece(tst, labels, 1.0), ece_test_despues=ece(tst, labels, t),
               brier_test_antes=brier(tst, labels, 1.0), brier_test_despues=brier(tst, labels, t),
               exactitud_test=exactitud(tst, labels))
    rec["ece_empeora"] = rec["ece_test_despues"] > rec["ece_test_antes"] + 1e-9
    if rec["nll_test_despues"] < rec["nll_test_antes"] - 1e-9:
        rec.update(aceptada=True, marca="calibrada", motivo="la NLL en test mejora" + (" (aviso: el ECE empeora)" if rec["ece_empeora"] else ""))
    else:
        rec["motivo"] = "la NLL en test no mejora: se mantiene sin calibrar"
    return rec


class CalibrationStore:
    """Un JSON {hash: registro}. Solo los registros `aceptada` entregan temperatura. Cualquier cambio de hash = sin calibrar."""

    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        if self._path is None:
            from app.platform_support import paths
            self._path = paths.data_dir() / "decide_calibration.json"
        return self._path

    def _leer(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def guardar(self, rec: dict) -> None:
        with self._lock:
            d = self._leer()
            d[rec["hash"]] = rec
            self.path.parent.mkdir(parents=True, exist_ok=True)
            from app.platform_support.fsutil import atomic_write_json
            atomic_write_json(self.path, d, ensure_ascii=False, indent=1)

    def obtener(self, model: str, quant: str, labels: list[str], pregunta: str | None = None) -> dict | None:
        rec = self._leer().get(D.hash_calibracion(model, quant, labels, pregunta))
        return rec if rec and rec.get("aceptada") else None

    def parametros(self, model: str, quant: str, n_opciones: int, pregunta: str | None = None) -> dict:
        """kwargs para `decide`: {temperatura, hash_temperatura}; vacío si no hay calibración vigente (⇒ sin calibrar).
        `n_opciones` = nº de opciones SIN contar «ninguna / no sé»."""
        labels = D.etiquetas(n_opciones + 1)
        rec = self.obtener(model, quant, labels, pregunta)
        return {"temperatura": rec["temperatura"], "hash_temperatura": rec["hash"]} if rec else {}

    def revocar(self, hash_: str) -> bool:
        with self._lock:
            d = self._leer()
            if hash_ not in d:
                return False
            del d[hash_]
            from app.platform_support.fsutil import atomic_write_json
            atomic_write_json(self.path, d, ensure_ascii=False, indent=1)
            return True

    def listar(self) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "etiquetas"} for r in self._leer().values()]
