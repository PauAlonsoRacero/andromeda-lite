"""canaries.py — canarios tipados de compactación (Fase 2.3).

Un resumen (sobre todo de un modelo pequeño) puede perder justo lo que no debe: una regla, una ruta, una decisión o una
restricción. Antes de resumir se extraen, SIN modelo, esos datos de los mensajes antiguos; después se comprueba que sigan en el
bloque de resumen y los que falten se añaden LITERALES. Así el recall final de los canarios es 1.0 por construcción, y el recall
del resumen sin reparar se mide y se informa (si baja, el resumidor es flojo).

Tipos: rule (órdenes duraderas del usuario) · path (archivos tocados) · decision · constraint.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

DECISION = re.compile(r"\b(?:hemos decidido|he decidido|decidimos|decidido|vamos a usar|usaremos|elegimos|nos quedamos con|"
                      r"we decided|we'll use|let's go with|decision:|decisión:|"
                      # AUD-CTX-06: catalán
                      r"hem decidit|he decidit|decidim|farem servir|utilitzarem|usarem|triem|ens quedem amb|decisió:)\b", re.I)
CONSTRAINT = re.compile(r"\b(?:no más de|como máximo|máximo de|mínimo de|solo si|sólo si|sin usar|no uses|no toques|"
                        r"at most|at least|only if|without using|do not touch|must not|límite de|presupuesto de|"
                        # AUD-CTX-06: catalán
                        r"no més de|com a màxim|com a mínim|només si|sense fer servir|sense utilitzar|no toquis|límit de|"
                        r"pressupost de)\b", re.I)
MAX_PER_TYPE = 6
CHARS = 220


@dataclass(frozen=True)
class Canary:
    kind: str     # rule | path | decision | constraint
    text: str

    def present_in(self, block: str) -> bool:
        return " ".join(self.text.split()).lower() in " ".join(block.split()).lower()


def _sentences(m: dict) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", str(m.get("content", ""))) if s.strip()]


def extract(old: list[dict]) -> list[Canary]:
    from app.context.compact import pinned_directives
    from app.context.facts import extract_facts
    out: list[Canary] = [Canary("rule", t) for t in pinned_directives(old)]
    f = extract_facts(old)
    out += [Canary("path", p) for p in (f["written"] + f["read"])[:MAX_PER_TYPE * 2]]
    dec, con = [], []
    for m in old:
        if m.get("role") not in ("user", "assistant") or m.get("tool_calls"):
            continue
        for s in _sentences(m):
            s = " ".join(s.split())[:CHARS]
            if s.endswith("?"):
                continue
            if DECISION.search(s) and s not in dec:
                dec.append(s)
            if CONSTRAINT.search(s) and m.get("role") == "user" and s not in con:
                con.append(s)
    out += [Canary("decision", s) for s in dec[-MAX_PER_TYPE:]] + [Canary("constraint", s) for s in con[-MAX_PER_TYPE:]]
    seen, uniq = set(), []
    for c in out:
        if (c.kind, c.text) not in seen:
            seen.add((c.kind, c.text))
            uniq.append(c)
    return uniq


def check(block: str, canaries: list[Canary]) -> dict:
    """Recall por tipo y global frente a un texto. `missing` = lo que falta."""
    por: dict[str, list[bool]] = {}
    missing = []
    for c in canaries:
        ok = c.present_in(block)
        por.setdefault(c.kind, []).append(ok)
        if not ok:
            missing.append(c)
    total = sum(len(v) for v in por.values())
    return {"recall": (sum(sum(v) for v in por.values()) / total) if total else 1.0,
            "by_kind": {k: sum(v) / len(v) for k, v in por.items()}, "missing": missing, "total": total}


def repair(block: str, missing: list[Canary]) -> str:
    if not missing:
        return block
    return block + "\nDatos que no deben perderse (literal):\n" + "\n".join(f"- [{c.kind}] {c.text}" for c in missing)
