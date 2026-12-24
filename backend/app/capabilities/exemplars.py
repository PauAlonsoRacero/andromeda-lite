"""exemplars.py — AND-309/310/311: índice de ejemplares (vecinos más cercanos) para el enrutado de MODELOS, bucle de aprendizaje
con juez a ciegas y escritura protegida, y ablación de señales. Ningún embedding toca los filtros duros ni el suelo de riesgo."""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from app.platform_support.fsutil import atomic_write_text

from .embedder import cosine
from .evalbench import wilson

LEVELS = ["low", "mid", "high", "ultra"]
DUP_COSINE = 0.95


@dataclass
class Exemplar:
    vec: list[float]
    level: str
    source: str = "seed"            # seed (inmutable) | judge | manual | verified
    date: str = ""
    text_hash: str = ""
    flips: int = 0


class ExemplarIndex:
    """kNN con voto ponderado y margen. Guardado en un archivo versionado con el identificador del embebedor (AND-191)."""

    def __init__(self, embedder_key: str, path: str | Path | None = None, *, k: int = 5, min_margin: float = 0.25):
        self.embedder_key, self.path, self.k, self.min_margin = embedder_key, Path(path) if path else None, k, min_margin
        self.items: list[Exemplar] = []
        self.eval_hashes: set[str] = set()                # el conjunto de evaluación NUNCA entra
        self._load()

    def _load(self) -> None:
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if d.get("embedder_key") == self.embedder_key:       # otro embebedor → se descarta (se reconstruye desde las semillas)
                    self.items = [Exemplar(**x) for x in d.get("items", [])]
            except (OSError, ValueError, TypeError):
                self.items = []

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, json.dumps({"embedder_key": self.embedder_key, "items": [x.__dict__ for x in self.items]}))

    def invalidate_if_changed(self, embedder_key: str) -> bool:
        if embedder_key != self.embedder_key:
            self.embedder_key, self.items = embedder_key, []
            return True
        return False

    def predict(self, vec: Sequence[float]) -> tuple[str | None, float]:
        """→ (nivel votado, margen en [0,1]). Sin ejemplares: (None, 0)."""
        if not self.items:
            return None, 0.0
        vecinos = sorted(((cosine(vec, x.vec), x) for x in self.items), key=lambda t: -t[0])[: self.k]
        votos: dict[str, float] = {}
        for s, x in vecinos:
            votos[x.level] = votos.get(x.level, 0.0) + max(s, 0.0)
        tot = sum(votos.values()) or 1.0
        orden = sorted(votos.items(), key=lambda t: -t[1])
        ganador = orden[0]
        segundo = orden[1][1] if len(orden) > 1 else 0.0
        return ganador[0], (ganador[1] - segundo) / tot

    def decide(self, vec: Sequence[float], rules_level: str) -> tuple[str, str]:
        """Nunca baja de nivel por incertidumbre: con margen bajo sube al más seguro (o conserva el de las reglas)."""
        lvl, margen = self.predict(vec)
        if lvl is None:
            return rules_level, "sin ejemplares: reglas"
        if margen < self.min_margin:
            seguro = LEVELS[min(len(LEVELS) - 1, max(LEVELS.index(lvl), LEVELS.index(rules_level)) + 1)]
            return seguro, f"margen bajo ({margen:.2f}): sube al nivel más seguro"
        if LEVELS.index(lvl) < LEVELS.index(rules_level):
            return rules_level, f"vecinos proponen {lvl} pero las reglas exigen {rules_level} (no se baja)"
        return lvl, f"vecinos → {lvl} (margen {margen:.2f})"

    # ── escritura protegida (AND-310) ────────────────────────────────────────
    def add(self, vec: Sequence[float], level: str, *, source: str, text_hash: str = "", max_per_level: int = 200, seed: bool = False) -> tuple[bool, str]:
        if level not in LEVELS:
            return False, "nivel no válido"
        if text_hash and text_hash in self.eval_hashes:
            return False, "pertenece al conjunto de evaluación"
        if any(cosine(vec, x.vec) >= DUP_COSINE for x in self.items):
            return False, "casi duplicado"
        if sum(1 for x in self.items if x.level == level and x.source != "seed") >= max_per_level and not seed:
            return False, "tope de inserciones por ruta"
        self.items.append(Exemplar(list(vec), level, "seed" if seed else source, time.strftime("%Y-%m-%d"), text_hash))
        self.save()
        return True, "añadido"

    def revise(self, idx: int, new_level: str) -> tuple[bool, str]:
        """Invertir un veredicto exige histéresis (2 inversiones); las semillas son inmutables."""
        x = self.items[idx]
        if x.source == "seed":
            return False, "ejemplar inicial inmutable"
        x.flips += 1
        if x.flips < 2:
            return False, "histéresis: falta otro veredicto en el mismo sentido"
        x.level, x.flips = new_level, 0
        self.save()
        return True, "invertido"

    def remove(self, idx: int) -> bool:                   # herramienta de revisión manual
        if 0 <= idx < len(self.items) and self.items[idx].source != "seed":
            del self.items[idx]
            self.save()
            return True
        return False


def blind_verdict(resp_cheap: str, resp_strong: str, judge: Callable[[str, str], str], rng: random.Random | None = None, *,
                  verifiable: Callable[[str], bool] | None = None) -> tuple[str | None, str]:
    """Compara a ciegas (orden aleatorio). Regla de adecuación: si la barata basta, la ruta correcta es la barata.
    Con comprobación verificable (pruebas) manda ella y no el juez. Veredicto dudoso → None (no escribe)."""
    if verifiable is not None:
        a, b = verifiable(resp_cheap), verifiable(resp_strong)
        if a:
            return "cheap", "la barata pasa la comprobación"
        return ("strong", "solo la fuerte pasa") if b else (None, "ninguna pasa: no se aprende")
    rng = rng or random.Random()
    orden = [("cheap", resp_cheap), ("strong", resp_strong)]
    rng.shuffle(orden)
    v = judge(orden[0][1], orden[1][1])                    # «A» | «B» | «EMPATE» | otra cosa = dudoso
    if v == "EMPATE":
        return "cheap", "empate: basta la barata"
    if v in ("A", "B"):
        gana = orden[0][0] if v == "A" else orden[1][0]
        return ("cheap" if gana == "cheap" else "strong"), f"el juez prefiere la {gana}"
    return None, "veredicto dudoso"


@dataclass
class LearningLoop:
    index: ExemplarIndex
    budget_runs: int = 20                                   # tope de ejecuciones alternativas (duplican el coste)
    sample_rate: float = 0.05
    margin_trigger: float = 0.25
    runs: int = 0
    rng: random.Random = field(default_factory=random.Random)

    def should_probe(self, margin: float) -> bool:
        return self.runs < self.budget_runs and (margin < self.margin_trigger or self.rng.random() < self.sample_rate)

    def learn(self, vec, text_hash: str, cheap_level: str, strong_level: str, verdict: str | None) -> tuple[bool, str]:
        self.runs += 1
        if verdict is None:
            return False, "veredicto dudoso: no escribe"
        return self.index.add(vec, cheap_level if verdict == "cheap" else strong_level, source="judge", text_hash=text_hash)


# ── ablación (AND-311) ──────────────────────────────────────────────────────
def run_ablation(cases: Sequence, configs: dict[str, Callable[[object], tuple[bool, float]]]) -> dict:
    """`configs[nombre](caso)` → (¿calidad conservada?, coste). Informe con intervalos de Wilson por configuración."""
    rep = {}
    for name, fn in configs.items():
        res = [fn(c) for c in cases]
        k = sum(1 for ok, _ in res if ok)
        rep[name] = {"n": len(res), "quality": k / len(res) if res else None, "ci": wilson(k, len(res)), "cost": sum(c for _, c in res)}
    return rep


def decide_signals(report: dict, baseline: str = "rules") -> dict[str, bool]:
    """Una señal se adopta solo si mejora la calidad conservada con intervalos que no se solapan, o iguala la calidad con menor coste."""
    base = report[baseline]
    out = {}
    for name, r in report.items():
        if name == baseline:
            continue
        mejora = r["ci"][0] > base["ci"][1]
        mismo_nivel = r["ci"][0] <= base["ci"][1] and r["ci"][1] >= base["ci"][0]
        out[name] = bool(mejora or (mismo_nivel and r["quality"] >= base["quality"] and r["cost"] < base["cost"] * 0.9))
    return out
