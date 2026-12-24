"""
quality_history.py — Serie temporal de calidad + detección de drift + SLO.

Las métricas instantáneas dicen cómo va AHORA; esto guarda cómo ha ido EN EL
TIEMPO para poder ver degradación (drift) y comprobar SLOs. Es lo que separa
"tengo un dashboard" de "vigilo la salud del servicio y sé cuándo empeora".

- snapshot(): toma una foto (éxito, latencias, satisfacción) limitada a una por
  cubo de tiempo (por defecto 5 min) para no inflar la serie.
- assess_slo(): compara la ventana reciente contra los umbrales SLO y contra una
  ventana base anterior → estado (ok/breach) y tendencia (mejora/estable/empeora).

Persiste en JSON (local-first), escritura atómica, thread-safe.
"""
from __future__ import annotations

import time
from pathlib import Path

from app.mlops.docstore import DocStore

_MAX_POINTS = 500
_BUCKET_SECONDS = 300   # 1 snapshot cada 5 min como máximo
# Peticiones mínimas para evaluar el SLO con algo de sentido estadístico.
MIN_REQUESTS_FOR_SLO = 20

# Objetivos de nivel de servicio (SLO) por defecto. Ajustables por entorno.
DEFAULT_SLO = {
    "success_rate_min": 95.0,    # % de peticiones con éxito
    "p95_latency_max": 8000.0,   # ms
    "satisfaction_min": 70.0,    # % de 👍 sobre el total de votos
}


class QualityHistory:
    def __init__(self, path: str | Path, slo: dict | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.slo = {**DEFAULT_SLO, **(slo or {})}
        self._doc = DocStore(self.path, lambda: {"points": []})   # SQLite con transacciones

    def _write(self, data: dict) -> None:           # compatibilidad: sustituye el documento
        self._doc.replace(data)

    def _read(self) -> dict:
        d = self._doc.read()
        d.setdefault("points", [])
        return d

    def snapshot(self, metrics: dict, satisfaction: float | None) -> bool:
        """Añade una foto si ha pasado el cubo de tiempo. Devuelve True si guardó.

        `metrics` es el dict de MetricsCollector.get_summary().
        Si no hay peticiones registradas, no guarda nada (evita ruido de ceros).
        """
        total = metrics.get("total_requests", 0)
        if not total:
            return False
        now = time.time()
        with self._doc.tx() as data:
            data.setdefault("points", [])
            pts = data["points"]
            if pts and (now - pts[-1]["t"]) < _BUCKET_SECONDS:
                return False   # mismo cubo de tiempo: no duplicar
            pts.append({
                "t": now,
                "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                "requests": total,
                "success_rate": metrics.get("success_rate_pct"),
                "p50": metrics.get("p50_latency_ms"),
                "p95": metrics.get("p95_latency_ms"),
                "degradation_rate": metrics.get("degradation_rate_pct"),
                "satisfaction": satisfaction,
            })
            data["points"] = pts[-_MAX_POINTS:]
            return True

    def series(self) -> list[dict]:
        return self._read()["points"]

    def assess_slo(self) -> dict:
        """Estado SLO actual + tendencia (drift) comparando ventanas recientes."""
        pts = self._read()["points"]
        out: dict = {"slo": self.slo, "n_points": len(pts), "status": {}, "trend": {}}
        if not pts:
            return out

        recent = pts[-1]
        # Con muy pocas peticiones, "cumple/incumple" no significa nada: con 2
        # mensajes, uno lento ya "rompe" el p95. Se exige una muestra mínima.
        out["min_requests"] = MIN_REQUESTS_FOR_SLO
        if (recent.get("requests") or 0) < MIN_REQUESTS_FOR_SLO:
            out["insufficient"] = True
            out["requests"] = recent.get("requests") or 0
            return out
        # Estado SLO con el punto más reciente.
        def _ok(val, thr, mode):
            if val is None:
                return None
            return (val >= thr) if mode == "min" else (val <= thr)

        out["status"] = {
            "success_rate": {"value": recent["success_rate"],
                             "ok": _ok(recent["success_rate"], self.slo["success_rate_min"], "min")},
            "p95_latency":  {"value": recent["p95"],
                             "ok": _ok(recent["p95"], self.slo["p95_latency_max"], "max")},
            "satisfaction": {"value": recent["satisfaction"],
                             "ok": _ok(recent["satisfaction"], self.slo["satisfaction_min"], "min")},
        }

        # Tendencia (drift): media de la última mitad vs la mitad anterior.
        out["trend"] = self._trend(pts)
        out["breaching"] = any(s["ok"] is False for s in out["status"].values())
        return out

    def drift_alerts(self) -> list[dict]:
        """Alertas listas para /api/alerts: SLO incumplido o métrica que se degrada (ENV-MLOPS-04). Sin muestra mínima, nada."""
        a = self.assess_slo()
        out: list[dict] = []
        for k, st in (a.get("status") or {}).items():
            if st.get("ok") is False:
                out.append({"level": "warning", "kind": "slo", "metric": k, "value": st.get("value"), "title": f"SLO incumplido: {k}"})
        for k, t in (a.get("trend") or {}).items():
            if t.get("direction") == "degrading":
                out.append({"level": "warning", "kind": "drift", "metric": k, "from": t["from"], "to": t["to"],
                            "title": f"Calidad a la baja: {k}"})
        return out

    @staticmethod
    def _trend(pts: list[dict]) -> dict:
        """Compara la mitad reciente con la anterior para cada métrica."""
        if len(pts) < 4:
            return {}
        mid = len(pts) // 2
        prev, recent = pts[:mid], pts[mid:]

        def _avg(rows, key):
            vals = [r[key] for r in rows if r.get(key) is not None]
            return sum(vals) / len(vals) if vals else None

        trend = {}
        for key, better in (("satisfaction", "up"), ("success_rate", "up"),
                            ("p95", "down"), ("p50", "down")):
            a, b = _avg(prev, key), _avg(recent, key)
            if a is None or b is None:
                continue
            delta = b - a

            # Las métricas que YA son un porcentaje se comparan en PUNTOS
            # porcentuales, no en variación relativa: pasar del 8% al 41% de
            # satisfacción no es "+510%", es "+33 puntos". El número relativo
            # se dispara con bases pequeñas y resulta absurdo en pantalla.
            es_porcentaje = key in ("satisfaction", "success_rate")
            if es_porcentaje:
                cambio = delta                      # puntos porcentuales
                umbral = 3                          # 3 puntos
            else:
                cambio = (delta / a * 100) if a else 0.0    # variación relativa
                umbral = 3                          # 3 %

            if abs(cambio) < umbral:
                direction = "stable"
            elif (delta > 0 and better == "up") or (delta < 0 and better == "down"):
                direction = "improving"
            else:
                direction = "degrading"
            trend[key] = {"from": round(a, 1), "to": round(b, 1),
                          "change_pct": round(cambio, 1), "direction": direction,
                          # La interfaz necesita saber cómo rotular el número.
                          "unit": "pp" if es_porcentaje else "%"}
        return trend
