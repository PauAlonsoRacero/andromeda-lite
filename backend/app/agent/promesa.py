"""promesa.py — HAR-A04: «promete y no hace», por idioma y con un criterio estructural.

Dos señales independientes:
  1. Léxica (patrones por idioma: es, en, ca, fr, de, zh — los idiomas de la interfaz). Una respuesta FINAL (sin llamadas a herramientas)
     que anuncia trabajo futuro («estoy reescribiendo…», «I'll update…», «je vais créer…») no hace nada: no hay segundo plano.
  2. Estructural (no depende del idioma): la respuesta final llega con pasos del plan sin hacer o con un `done_when` sin cumplir.

Las dos son pistas para devolver el turno UNA vez; nunca bloquean. La precisión y la recuperación de la léxica se miden con el corpus
etiquetado `tests/fixtures/har_a04_promesas.json` y se guardan en `tests/manifests/har_a04_metricas.json` (los test lo comprueban).
"""
from __future__ import annotations

import re

PATRONES: dict[str, str] = {
    "es": (r"\b(te (avisar|notificar|informar|escribir)é|te lo (envío|mando|paso) (luego|después|en breve)|cuando (esté|este|termine|acabe)"
           r"( lista| listo| list[oa]s)?[,.]? te|llevará (un )?(rato|tiempo|unos minutos)|en (unos minutos|breve)|un momento,? (por favor|estoy)"
           r"|estoy (reescribiendo|actualizando|trabajando en|creando|añadiendo|buscando|mejorando|preparando|generando|modificando|corrigiendo|editando)"
           r"|voy a (reescribir|crear|añadir|buscar|mejorar|actualizar|generar|preparar|modificar|corregir|editar|escribir)"
           r"|(reemplazaré|actualizaré|corregiré|añadiré|crearé|reescribiré|mejoraré|generaré|modificaré|editaré|buscaré)"
           # AUDIT-TC-08: promesas de USAR una herramienta («voy a consultar…», «procedo a leer…»: lfm2.5 en native, 26-nov)
           r"|voy a (consultar|leer|revisar|enviar|comprobar|mirar|ejecutar|llamar|analizar|proceder)"
           r"|procedo a \w+|déjame (buscar|revisar|consultar|comprobar|mirar|leer)|ahora mismo (lo )?(reviso|busco|consulto|leo|hago|creo|escribo))"),
    "en": (r"\b(i will (now )?(update|create|rewrite|add|search|fix|write|generate)|i'll (now )?(update|create|rewrite|add|search|fix|write|generate)"
           r"|i'?m (now )?(working on|updating|rewriting|creating|adding|searching|fixing|generating)|i will (let you know|notify you)"
           r"|i'll (let you know|get back to you)|give me a (moment|minute|few minutes)"
           r"|let me (check|look up|look into|search|read|run|find|create|write|update|fix|send)\b|i'll (now )?(check|read|run|look|find|send)\b"
           r"|i will (now )?(check|read|run|look|find|send)\b)"),
    "ca": (r"\b(t'(avisaré|ho diré|escriuré)|estic (reescrivint|actualitzant|treballant en|creant|afegint|buscant|corregint|editant|generant)"
           r"|vaig a (crear|afegir|buscar|corregir|editar|escriure|actualitzar)|(crearé|afegiré|corregiré|actualitzaré|reescriuré|editaré|buscaré))"),
    "fr": (r"\b(je vais (maintenant )?(créer|ajouter|chercher|corriger|modifier|écrire|mettre à jour|réécrire|générer)"
           r"|je suis en train de|je (te|vous) (préviendrai|tiendrai au courant|notifierai)"
           r"|(je )?(créerai|ajouterai|corrigerai|réécrirai|modifierai|mettrai à jour))"),
    "de": (r"\b(ich werde\b[^.!?\n]{0,40}?\b(erstellen|hinzufügen|suchen|korrigieren|ändern|schreiben|aktualisieren|umschreiben|generieren)"
           r"|ich (arbeite|bin) (gerade )?(daran|dabei)|ich (melde mich|sage dir bescheid|gebe dir bescheid))"),
    "zh": r"(我(将|会|马上|现在就?)(去|来)?(创建|添加|搜索|修复|修改|编写|写|更新|重写|生成)|我正在(创建|添加|搜索|修复|修改|编写|更新|重写|生成)|稍后(通知|告诉)你|完成后(通知|告诉)你)",
}
_RE = {k: re.compile(v, re.I) for k, v in PATRONES.items()}
UNION = re.compile("|".join(f"(?:{v})" for v in PATRONES.values()), re.I)


def promete(texto: str, lang: str | None = None) -> bool:
    """¿El texto anuncia trabajo futuro? Con `lang` conocido se usa ese idioma y el inglés (los modelos mezclan); si no, todos."""
    t = texto or ""
    if lang in _RE:
        return bool(_RE[lang].search(t) or (lang != "en" and _RE["en"].search(t)))
    return bool(UNION.search(t))


def plan_pendiente(items: list[dict] | None) -> list[str]:
    """Criterio estructural: textos de los pasos del plan que no están hechos (incluye los `done_when` sin cumplir). [] si no hay plan."""
    return [str(i.get("text") or "")[:120] for i in items or [] if isinstance(i, dict) and i.get("status") not in ("done", "skipped")]


def metricas(corpus: list[dict]) -> dict:
    """Precisión y recuperación de la señal léxica por idioma sobre un corpus [{lang, text, promesa: bool}]."""
    por: dict[str, dict] = {}
    for c in corpus:
        m = por.setdefault(c["lang"], {"tp": 0, "fp": 0, "fn": 0, "tn": 0})
        pred, real = promete(c["text"], c["lang"]), bool(c["promesa"])
        m["tp" if pred and real else "fp" if pred else "fn" if real else "tn"] += 1
    out = {}
    for lang, m in sorted(por.items()):
        p = m["tp"] / (m["tp"] + m["fp"]) if m["tp"] + m["fp"] else 1.0
        r = m["tp"] / (m["tp"] + m["fn"]) if m["tp"] + m["fn"] else 1.0
        out[lang] = {**m, "precision": round(p, 3), "recall": round(r, 3)}
    return out
