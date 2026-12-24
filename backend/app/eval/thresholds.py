"""thresholds.py — registro de umbrales certificados e informe de evaluación (DC-04). Sin red; E/S solo en guardar/cargar.

Cada umbral se guarda con el hash de (modelo, cuantización, prompt, etiquetas) que entrega D1: si el hash actual no coincide,
``obtener`` devuelve None y la decisión vuelve a «sin umbral» (= no se automatiza y se pregunta).
Fichero por defecto: ``<data_dir>/decision_thresholds.json`` o ANDROMEDA_DECISION_THRESHOLDS_FILE.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.core.decision_guarantees import Candidato, ResultadoUmbral, certificar_umbral, evaluar_en_prueba

VERSION = 1


def ruta_por_defecto() -> Path:
    env = os.environ.get("ANDROMEDA_DECISION_THRESHOLDS_FILE", "").strip()
    if env:
        return Path(env)
    from app.platform_support import paths
    return Path(paths.data_dir()) / "decision_thresholds.json"


def resultado_desde_dict(d: dict[str, Any]) -> ResultadoUmbral:
    d = dict(d)
    d["candidatos"] = [Candidato(**c) for c in d.get("candidatos", [])]
    return ResultadoUmbral(**d)


class RegistroUmbrales:
    def __init__(self) -> None:
        self._e: dict[str, dict[str, Any]] = {}

    def registrar(self, tipo: str, hash_decision: str, res: ResultadoUmbral) -> None:
        self._e[tipo] = {"tipo": tipo, "hash_decision": hash_decision, "resultado": res.as_dict()}

    def obtener(self, tipo: str, hash_actual: str) -> ResultadoUmbral | None:
        """None si no existe o si cambió modelo/cuantización/prompt/etiquetas (hash distinto)."""
        e = self._e.get(tipo)
        if not e or e["hash_decision"] != hash_actual:
            return None
        return resultado_desde_dict(e["resultado"])

    def resumen(self) -> list[dict[str, Any]]:
        out = []
        for t, e in sorted(self._e.items()):
            r = e["resultado"]
            out.append({"tipo": t, "hash_decision": e["hash_decision"], "automatizar": r["automatizar"], "umbral": r["umbral"],
                        "razon": r["razon"], "marca": r["marca"], "objetivo": r["objetivo"], "alpha": r["alpha"],
                        "cobertura_certificada": r["cobertura_certificada"], "auroc": r["auroc"], "aurc": r["aurc"], "ece": r["ece"]})
        return out

    def detalle(self, tipo: str) -> dict[str, Any] | None:
        return self._e.get(tipo)

    def guardar(self, ruta: str | Path) -> None:
        p = Path(ruta)
        p.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(p, {"version": VERSION, "umbrales": self._e}, ensure_ascii=False, indent=1)

    @classmethod
    def cargar(cls, ruta: str | Path) -> "RegistroUmbrales":
        r = cls()
        p = Path(ruta)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == VERSION and isinstance(data.get("umbrales"), dict):
                r._e = data["umbrales"]
        except (OSError, ValueError):
            pass                                            # ausente o corrupto -> vacío = nada se automatiza
        return r


def informe(calibracion: list[tuple[float, bool]], prueba: list[tuple[float, bool]] | None = None, **kw: Any) -> dict[str, Any]:
    """Informe DC-04: umbral con garantía + AUROC, AURC, ECE y cobertura certificada (+ comprobación en prueba si se da)."""
    res = certificar_umbral(calibracion, **kw)
    out: dict[str, Any] = {"resultado": res.as_dict(), "marca": res.marca}
    if prueba is not None:
        out["prueba"] = evaluar_en_prueba(res, prueba)
    return out
