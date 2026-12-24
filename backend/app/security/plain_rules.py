"""core/plain_rules.py — NEW-43: reglas en lenguaje llano compiladas a política declarativa.

El usuario escribe «nunca enviar un presupuesto sin mi sí» o «never run commands after 22:00» y un TRADUCTOR DETERMINISTA (sin modelo)
lo convierte en una regla de la política declarativa (core/policy_decl): acción (deny/ask/allow), objetivos (herramientas o clases de
compromiso de NEW-42) y condiciones (importe, destinatarios, rutas, dominios, días y horas). La traducción se MUESTRA y solo se activa
cuando la persona confirma esa traducción concreta (huella). La aplica el motor determinista de core/policy_decl en el nivel 0 del
pipeline y en el motor del agente, nunca el modelo.

Lo que no se entiende NO se adivina: palabras vagas («cosas peligrosas», «a veces»), sin acción reconocible, sin verbo de política o con
polaridades contradictorias → se rechaza con una pregunta de aclaración. Antes de activar se detectan conflictos (permitir lo que otra
regla bloquea, o con policy.yaml) y duplicados.

Idiomas: español e inglés completos; catalán, francés y alemán con el vocabulario básico. Chino: no (se pide escribir la regla en otro
idioma en lugar de traducirla mal).

Una regla «permitir» no amplía nada: solo significa que esa regla no se opone (el resto del pipeline sigue decidiendo). Sirve para
detectar contradicciones y documentar la intención.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ACTIONS = ("deny", "ask", "allow")
_ORDEN = {"deny": 2, "ask": 1, "allow": 0, None: -1}
DAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


# ── vocabulario ────────────────────────────────────────────────────────────────────────────────────
_VAGUE = (r"cosas? peligros", r"lo importante", r"a veces", r"\bquizas?\b", r"\bprobablemente\b", r"\bnormalmente\b",
          r"\bdemasiad[oa]s?\b", r"\bsospechos", r"\blo que (tu )?creas\b", r"\bcuando (tu )?quieras\b", r"\bcasi nunca\b",
          r"dangerous stuff", r"\bsometimes\b", r"\bmaybe\b", r"\bprobably\b", r"\busually\b", r"\btoo much\b", r"\bsuspicious\b",
          r"whatever you (think|want)", r"\bhardly ever\b", r"\bpeut-etre\b", r"\bvielleicht\b", r"\bpotser\b")
# «sin mi sí / sin preguntarme / without asking» convierte «nunca X» en «preguntar antes de X».
_ASK = (r"\bsin (mi |tu )?(si|permiso|aprobacion|confirmacion|visto bueno|ok|consentimiento)\b", r"\bsin (preguntar|preguntarme|consultar|consultarme|avisar|avisarme|confirmar)",
        r"\bpreguntame\b", r"\bpregunta(me)? antes\b", r"\bpide(me)? (permiso|confirmacion|aprobacion)\b", r"\bcon mi (si|permiso|aprobacion)\b",
        r"\bconsultame\b", r"\bconfirma(me)? antes\b",
        r"\bwithout (my |your )?(ok|okay|approval|permission|consent|confirmation|sign-?off|yes)\b", r"\bwithout (asking|checking|confirming)",
        r"\bask (me )?(first|before)\b", r"\bconfirm (with me )?(first|before)\b", r"\bwith my (approval|permission|ok)\b", r"\bcheck with me\b",
        r"\bsense (el meu |la meva )?(permis|aprovacio|confirmacio)", r"\bpregunta'm\b",
        r"\bsans (mon |ma )?(accord|autorisation|permission|confirmation)", r"\bdemande[- ]moi\b",
        r"\bohne (meine |mein )?(zustimmung|erlaubnis|bestatigung|freigabe)", r"\bfrag mich\b")
_DENY = (r"\bnunca\b", r"\bjamas\b", r"\bno (debes|puedes|quiero que|se puede)\b", r"\bprohibid[oa]", r"\bbloquea\b", r"\bno\b",
         r"\bnever\b", r"\bdon'?t\b", r"\bdo not\b", r"\bmust not\b", r"\bmustn'?t\b", r"\bblock\b", r"\bforbid", r"\bno\b",
         r"\bmai\b", r"\bjamais\b", r"\bne (jamais|pas)\b", r"\bnie(mals)?\b", r"\bkein(e|en)?\b", r"\bnicht\b")
_ALLOW = (r"\bpermite\b", r"\bpuedes\b", r"\bdeja(le)? (que )?\b", r"\bsiempre puedes\b", r"\bestá permitido\b", r"\besta permitido\b",
          r"\ballow(ed)?\b", r"\byou (may|can)\b", r"\bit'?s ok to\b", r"\bpots\b", r"\bpermet\b", r"\btu peux\b", r"\bdarfst\b", r"\berlaub")

# Objetivos: (expresión, objetivos). Los «commitment:<clase>» son las clases de NEW-42.
_TARGETS = (
    (r"\b(presupuest|cotizaci|factur|pedido|quotes?\b|invoices?\b|estimates?\b|purchase orders?\b|pressupost|devis|angebot|rechnung)", ["commitment:quote"]),
    (r"\b(pag(ar|o|os|ues)|transferenc|transferir|cobr|reembols|pay(s|ing|ments?)?\b|transfer(s|ring)?\b|charges?\b|refunds?\b|payer|zahl)", ["commitment:pay"]),
    (r"\b(reserv|booking|book\b|book (a|an|the)\b|reserve\b|reservar|buchen)", ["commitment:book"]),
    (r"\b(publi(car|ques|ca)|tuite|tweet|post(ear|s)?\b|publish|publier|veroffentlich)", ["commitment:publish"]),
    (r"\b(envi(ar|es|e|o)|mand(ar|es|e)|correos?|emails?\b|e-?mails?\b|mensajes?|send(ing)?\b|messages?\b|replies|reply\b|forward|"
     r"enviar|envoyer|senden|nachricht)", ["commitment:send"]),
    (r"\b(compromisos?|commitments?|terceros|third part)", ["commitment:*"]),
    (r"\b(borr(ar|es|e|en)|elimin(ar|es|e)|suprimir|delet(e|ing)|remov(e|ing)|esborrar|supprimer|losch)", ["delete"]),
    (r"\b(ejecut(ar|es|e)|comandos?|terminal|shell|run(ning)? (commands?|scripts?)|commands?\b|executar|executer|ausfuhr|befehl)", ["run_command"]),
    (r"\b(buscar en (internet|la web|google)|busquedas? (web|en internet)|search(ing)? (the web|online|internet)|web search)", ["web_search"]),
    (r"\b(descarg(ar|ues)|naveg(ar|ues)|internet|web\b|abrir (enlaces|urls?|paginas)|download|brows(e|ing)|fetch|links?\b|urls?\b|telecharger|herunterlad)", ["fetch_url"]),
    (r"\b(edit(ar|es|e)|modific(ar|ques|a)|cambiar archivos|edit(ing)?\b|modify(ing)?|change files|modifier|andern)", ["edit_file", "apply_patch"]),
    (r"\b(escrib(ir|as|a)|crear archivos|crear ficheros|guardar archivos|sobrescrib|write( files?)?\b|create files?|overwrite|ecrire|schreiben)", ["write_file"]),
    (r"\b(mover|move files?|moving files?|deplacer|verschieb)", ["move"]),
)
_CUR = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "$": "USD", "usd": "USD", "dolar": "USD", "dolares": "USD", "dollar": "USD",
        "dollars": "USD", "£": "GBP", "gbp": "GBP", "libras": "GBP", "pounds": "GBP"}


@dataclass
class Compiled:
    ok: bool
    text: str
    lang: str = "es"
    rule: dict = field(default_factory=dict)
    translation: str = ""
    clarify: str = ""
    fingerprint: str = ""

    def as_dict(self) -> dict:
        return {"ok": self.ok, "text": self.text, "lang": self.lang, "rule": self.rule, "translation": self.translation,
                "clarify": self.clarify, "fingerprint": self.fingerprint}


def _lang(t: str) -> str:
    if re.search(r"[一-鿿]", t):
        return "zh"
    en = len(re.findall(r"\b(never|without|ask|allow|the|any|send|run|after|before|between|over|more than|commands?|files?)\b", t))
    es = len(re.findall(r"\b(nunca|sin|pregunta|permite|el|la|los|las|enviar|ejecutar|despues|antes|entre|mas de|archivos|un|una)\b", t))
    return "en" if en > es else "es"


def _hora(h: str, m: str | None, ampm: str | None) -> int:
    hh = int(h) % 24
    if ampm:
        a = ampm.lower().replace(".", "")
        if a.startswith("p") and hh < 12:
            hh += 12
        if a.startswith("a") and hh == 12:
            hh = 0
    mm = int(m) if m else 0
    if hh > 23 or mm > 59:
        raise ValueError("hora no válida")
    return hh * 60 + mm


_H = r"(\d{1,2})(?:[:h.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?|am|pm)?"


def _when(t: str) -> tuple[dict | None, str]:
    """Ventana de días/horas. Devuelve (when, aclaración). `outside` = la regla aplica FUERA de la ventana."""
    w: dict = {}
    # «fuera de» solo es horario si va con horas u «horario»; «fuera de src/» o «fuera de @empresa.es» no lo son.
    fuera = bool(re.search(r"\b(fuera (de|del)|outside( of)?|en dehors( de)?|ausserhalb|fora de)\s+(mi |el |del |the |my )?"
                           r"(horario|las \d|\d{1,2}([:h.]\d\d)?\s*(a|y|to|-)|working|office|business|hours|heures|arbeitszeit)", t))
    m = re.search(r"\b(?:entre las|entre|de|desde las|desde|between|from|from the hours of)\s+" + _H + r"\s*(?:y las|y|a las|a|hasta las|hasta|and|to|until|-)\s*" + _H, t)
    if m:
        w["from"], w["to"] = _hora(m.group(1), m.group(2), m.group(3)), _hora(m.group(4), m.group(5), m.group(6))
    else:
        m = re.search(r"\b(?:despues de las|despues de|a partir de las|after|past|apres|nach)\s+" + _H, t)
        if m:
            w["from"], w["to"] = _hora(m.group(1), m.group(2), m.group(3)), 24 * 60
        m2 = re.search(r"\b(?:antes de las|before|avant|vor)\s+" + _H, t)
        if m2 and "from" not in w:
            w["from"], w["to"] = 0, _hora(m2.group(1), m2.group(2), m2.group(3))
    if re.search(r"\b(fin(es)? de semana|weekends?|caps de setmana|week-?end|wochenende)\b", t):
        w["days"] = [5, 6]
    elif re.search(r"\b(entre semana|de lunes a viernes|dias laborables|weekdays?|monday to friday|en semaine|werktags)\b", t):
        w["days"] = [0, 1, 2, 3, 4]
    if fuera and not w:
        return None, "¿Qué horario? Escribe las horas, por ejemplo «fuera de 9:00 a 18:00» (no supongo un horario laboral)."
    if re.search(r"\b(por la noche|de noche|at night|la nuit|nachts|horario laboral|working hours|office hours)\b", t) and "from" not in w:
        return None, "¿Qué horas exactamente? Por ejemplo «entre las 22:00 y las 7:00»."
    if w:
        w["outside"] = fuera
    return (w or None), ""


def _amount(t: str) -> tuple[dict | None, str]:
    m = re.search(r"(?:mas de|superior(?:es)? a|por encima de|over|more than|above|exceeding|greater than|plus de|mehr als|mes de)\s*"
                  r"([€$£])?\s*(\d+(?:[.,]\d+)?)\s*(k\b|mil\b)?\s*(€|\$|£|eur(?:os?)?\b|usd\b|dolar(?:es)?\b|dollars?\b|gbp\b|libras\b|pounds\b)?", t)
    if not m:
        if re.search(r"\b(caro|caros|cara|expensive|mucho dinero|a lot of money|grande|big amounts?)\b", t):
            return None, "¿A partir de qué importe? Por ejemplo «más de 100 €»."
        return None, ""
    x = float(m.group(2).replace(",", "."))
    if m.group(3):
        x *= 1000
    simbolo = (m.group(1) or "").strip()
    palabra = (m.group(4) or "").strip().lower()
    cur = _CUR.get(simbolo, "") or _CUR.get(palabra, "") or _CUR.get(palabra.rstrip("s"), "")
    return {"over": x, "currency": cur}, ""


def _list_after(t: str, triggers: str) -> list[str]:
    m = re.search(r"\b(?:" + triggers + r")\s+(?P<lst>[^\s,;]+(?:\s*(?:,|\by\b|\bo\b|\band\b|\bor\b)\s*[^\s,;]+)*)", t)
    if not m:
        return []
    return [x.strip(" .'\"«»") for x in re.split(r"\s*(?:,|\by\b|\bo\b|\band\b|\bor\b)\s*", m.group("lst")) if x.strip(" .'\"«»")]


def _recipients(t: str) -> list[str]:
    """«a nadie fuera de @empresa.es», «salvo a ana@x.com», «outside example.com» → lista de destinatarios PERMITIDOS."""
    out = []
    for x in _list_after(t, r"(?:a nadie )?fuera de|salvo a|excepto a|menos a|que no sea de|outside( of)?|except( to)?|other than|anyone but"):
        if "@" in x or re.fullmatch(r"[\w-]+(\.[\w-]+)+", x):
            out.append(x if "@" in x else "@" + x)
    return out


def _domains(t: str) -> list[str]:
    out = []
    for x in _list_after(t, r"salvo de|excepto de|salvo|excepto|menos de|solo de|solo desde|except from|except|only from|other than"):
        x = x.lower().removeprefix("https://").removeprefix("http://").split("/")[0]
        if re.fullmatch(r"[\w-]+(\.[\w-]+)+", x) and "@" not in x:
            out.append(x)
    return out


def _paths(t: str) -> tuple[list[str], list[str]]:
    """(dentro, fuera): «fuera de src/» → solo se permite dentro de src/ (la regla aplica fuera); «en tmp/» → la regla aplica dentro."""
    fuera = [p for p in _list_after(t, r"fuera de( la carpeta)?|outside( of)?( the folder)?") if "/" in p or p.startswith(".")]
    dentro = [p for p in _list_after(t, r"(?:en|dentro de)( la carpeta)?|in( the folder)?|inside") if "/" in p]
    g = lambda p: p.rstrip("/") + "/**" if not any(c in p for c in "*?") else p
    return [g(p) for p in dentro], [g(p) for p in fuera]


def validate_rule(rule) -> dict:
    """Regla ya compilada (p. ej. escrita en policy.yaml bajo `rules:`): forma válida o ValueError. No se aceptan claves desconocidas."""
    if not isinstance(rule, dict) or rule.get("action") not in ACTIONS:
        raise ValueError("regla: «action» debe ser deny|ask|allow")
    tg = rule.get("targets")
    if not isinstance(tg, list) or not tg or not all(isinstance(x, str) for x in tg):
        raise ValueError("regla: «targets» debe ser una lista de herramientas o commitment:<clase>")
    permitidas = {"action", "targets", "when", "amount_over", "recipients_allowed", "domains_except", "paths_inside", "paths_outside"}
    extra = set(rule) - permitidas
    if extra:
        raise ValueError(f"regla: claves desconocidas {sorted(extra)}")
    return rule


def compile_rule(text: str) -> Compiled:
    """Frase → regla declarativa + traducción legible. Nada se activa aquí."""
    raw = str(text or "").strip()
    if not raw:
        return Compiled(False, raw, clarify="Escribe la regla, por ejemplo «nunca enviar un presupuesto sin mi sí».")
    if len(raw) > 400:
        return Compiled(False, raw[:400], clarify="La regla es demasiado larga: escribe una sola regla por línea.")
    t = _sin_acentos(raw.lower())
    lang = _lang(t)
    if lang == "zh":
        return Compiled(False, raw, "zh", clarify="Todavía no traduzco reglas en chino: escríbela en español o inglés para no aplicarla mal.")
    for v in _VAGUE:
        if re.search(v, t):
            return Compiled(False, raw, lang, clarify="La regla es ambigua (" + re.search(v, t).group(0) + "): di qué acción concreta y en qué caso.")
    if re.search(r"[;\n]", raw) or len(re.findall(r"\b(nunca|never|siempre|always)\b", t)) > 1:
        return Compiled(False, raw, lang, clarify="Parece que hay varias reglas: escribe una por línea.")
    # Polaridad
    ask = any(re.search(p, t) for p in _ASK)
    deny = any(re.search(p, t) for p in _DENY)
    sin_negacion = re.sub(r"\b(no|never|nunca|don'?t|do not|must not)\s+(\w+\s+){0,2}", " ", t)   # «no puedes» no es «puedes»
    allow = any(re.search(p, sin_negacion) for p in _ALLOW)
    if ask:
        action = "ask"                                         # «nunca X sin mi sí» = preguntar antes de X
    elif deny and allow:
        return Compiled(False, raw, lang, clarify="Dice a la vez permitir y bloquear: ¿cuál de las dos?")
    elif deny:
        action = "deny"
    elif allow:
        action = "allow"
    else:
        return Compiled(False, raw, lang, clarify="¿Quieres bloquearlo, que te pregunte antes o permitirlo? (empieza por «nunca», «pregúntame antes de» o «permite»)")
    # Objetivos
    targets: list[str] = []
    for rx, objs in _TARGETS:
        if re.search(rx, t):
            for o in objs:
                if o not in targets:
                    targets.append(o)
    if "commitment:*" in targets:
        targets = [x for x in targets if not x.startswith("commitment:") or x == "commitment:*"]
    # «enviar un presupuesto» → el presupuesto manda (no duplicar como «enviar»)
    if "commitment:send" in targets and any(x in targets for x in ("commitment:quote", "commitment:pay", "commitment:publish", "commitment:book")):
        targets.remove("commitment:send")
    if "web_search" in targets and "fetch_url" in targets and not re.search(r"\b(descarg|download|abrir|links?|urls?)", t):
        targets.remove("fetch_url")
    if not targets:
        return Compiled(False, raw, lang, clarify="No sé a qué acción se refiere. Usa una de estas: enviar, publicar, pagar, reservar, presupuesto, "
                                                  "borrar, ejecutar comandos, descargar, buscar en internet, escribir o editar archivos.")
    rule: dict = {"action": action, "targets": targets}
    when, q = _when(t)
    if q:
        return Compiled(False, raw, lang, clarify=q)
    if when:
        rule["when"] = when
    amount, q = _amount(t)
    if q:
        return Compiled(False, raw, lang, clarify=q)
    if amount:
        if not any(x.startswith("commitment:") for x in targets):
            return Compiled(False, raw, lang, clarify="Un límite de importe solo tiene sentido para pagos, presupuestos o reservas: ¿a qué acción se refiere?")
        rule["amount_over"] = amount
    recips = _recipients(t) if any(x.startswith("commitment:") for x in targets) else []
    if recips:
        rule["recipients_allowed"] = recips
    doms = _domains(t)
    if doms and any(x in ("fetch_url", "web_search") for x in targets):
        rule["domains_except"] = doms
    dentro, fuera = _paths(t)
    if dentro:
        rule["paths_inside"] = dentro
    if fuera:
        rule["paths_outside"] = fuera
    c = Compiled(True, raw, lang, rule, translate(rule, lang))
    c.fingerprint = fingerprint(raw, rule)
    return c


def fingerprint(text: str, rule: dict) -> str:
    return hashlib.sha256(json.dumps([text, rule], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


_NOMBRES = {
    "es": {"commitment:send": "enviar correos o mensajes", "commitment:publish": "publicar", "commitment:pay": "pagar o transferir dinero",
           "commitment:book": "reservar", "commitment:quote": "enviar presupuestos, facturas o pedidos", "commitment:*": "cualquier compromiso con terceros",
           "delete": "borrar", "run_command": "ejecutar comandos", "fetch_url": "descargar o abrir páginas web", "web_search": "buscar en internet",
           "write_file": "escribir archivos", "edit_file": "editar archivos", "apply_patch": "aplicar parches", "move": "mover archivos"},
    "en": {"commitment:send": "send emails or messages", "commitment:publish": "publish", "commitment:pay": "pay or transfer money",
           "commitment:book": "make bookings", "commitment:quote": "send quotes, invoices or orders", "commitment:*": "any commitment with third parties",
           "delete": "delete", "run_command": "run commands", "fetch_url": "download or open web pages", "web_search": "search the web",
           "write_file": "write files", "edit_file": "edit files", "apply_patch": "apply patches", "move": "move files"},
}


def _hhmm(m: int) -> str:
    return "24:00" if m >= 1440 else f"{m // 60:02d}:{m % 60:02d}"


def translate(rule: dict, lang: str = "es") -> str:
    """Traducción legible de vuelta: lo que el motor VA a aplicar (no lo que el usuario quiso decir)."""
    L = "en" if lang == "en" else "es"
    n = _NOMBRES[L]
    verbo = {"es": {"deny": "Bloquear", "ask": "Preguntarte antes de", "allow": "No oponerse a (no amplía permisos)"},
             "en": {"deny": "Block", "ask": "Ask you before", "allow": "Not object to (does not widen permissions)"}}[L][rule["action"]]
    partes = [f"{verbo}: " + ", ".join(n.get(x, x) for x in rule["targets"])]
    w = rule.get("when")
    if w:
        franja = ""
        if "from" in w:
            franja = f"{_hhmm(w['from'])}–{_hhmm(w['to'])}"
        dias = ""
        if w.get("days") == [5, 6]:
            dias = "fines de semana" if L == "es" else "weekends"
        elif w.get("days") == [0, 1, 2, 3, 4]:
            dias = "de lunes a viernes" if L == "es" else "Monday to Friday"
        cuando = " ".join(x for x in (dias, franja) if x)
        if L == "es":
            partes.append(("solo FUERA de " if w.get("outside") else "solo en ") + ("la franja " if "from" in w and not dias else "") + cuando)
        else:
            partes.append(("only OUTSIDE " if w.get("outside") else "only ") + cuando)
    a = rule.get("amount_over")
    if a:
        cur = a.get("currency") or ("cualquier moneda" if L == "es" else "any currency")
        partes.append(f"si el importe supera {a['over']:g} {cur} (o no se puede leer)" if L == "es" else f"if the amount exceeds {a['over']:g} {cur} (or cannot be read)")
    if rule.get("recipients_allowed"):
        lst = ", ".join(rule["recipients_allowed"])
        partes.append(f"si algún destinatario no es {lst}" if L == "es" else f"if any recipient is not {lst}")
    if rule.get("domains_except"):
        lst = ", ".join(rule["domains_except"])
        partes.append(f"salvo en {lst}" if L == "es" else f"except on {lst}")
    if rule.get("paths_inside"):
        partes.append(("solo en " if L == "es" else "only in ") + ", ".join(rule["paths_inside"]))
    if rule.get("paths_outside"):
        partes.append(("solo fuera de " if L == "es" else "only outside ") + ", ".join(rule["paths_outside"]))
    return " · ".join(partes)


# ── evaluación determinista ────────────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now()


def _en_ventana(w: dict, now: datetime) -> bool:
    dia_ok = not w.get("days") or now.weekday() in w["days"]
    if "from" in w:
        m = now.hour * 60 + now.minute
        a, b = int(w["from"]), int(w["to"])
        hora_ok = (a <= m < b) if a <= b else (m >= a or m < b)       # franja que cruza la medianoche
    else:
        hora_ok = True
    dentro = dia_ok and hora_ok
    return not dentro if w.get("outside") else dentro


def _path_of(args: dict) -> str | None:
    for k in ("path", "dst", "src", "file"):
        if args.get(k):
            return str(args[k]).replace("\\", "/")
    return None


def _glob_ok(p: str, globs: list[str]) -> bool:
    import fnmatch
    return any(fnmatch.fnmatch(p, g) or (g.endswith("/**") and (p == g[:-3] or p.startswith(g[:-2]))) for g in globs)


# Mismo efecto con otro nombre (núcleo, agente, CLI): una regla sobre «borrar» cubre todas las formas de borrar.
_ALIAS = {
    "delete": ("delete_file", "delete_path", "remove", "rm", "rmdir", "move_to_trash"),
    "run_command": ("run", "exec", "execute", "shell", "bash", "cli", "run_cli", "sandbox_run"),
    "write_file": ("create_file", "write", "write_document"),
    "edit_file": ("append_file",),
    "fetch_url": ("http_request", "open_url", "browse"),
}


def applies(rule: dict, tool: str, args: dict | None, now: datetime | None = None) -> bool:
    """¿Esta regla afecta a ESTA llamada? (objetivo + condiciones). Pura y determinista."""
    args = args if isinstance(args, dict) else {}
    base = str(tool).split("__")[-1]
    com = None
    tgt = False
    for x in rule.get("targets") or []:
        if x.startswith("commitment:"):
            if com is None:
                try:
                    from app.security import commitments
                    ev = commitments.evaluate(tool, args)
                    com = ev.commitment if ev.is_commitment else False
                except Exception:                                    # noqa: BLE001
                    com = False
            if com and (x == "commitment:*" or x == "commitment:" + com.kind):
                tgt = True
        elif base == x or base in _ALIAS.get(x, ()):
            tgt = True
    if not tgt:
        return False
    w = rule.get("when")
    if w and not _en_ventana(w, now or _now()):
        return False
    a = rule.get("amount_over")
    if a:
        if not com:
            return False
        if com.amount is None:
            if not com.amount_raw:
                return False                 # no hay importe: no puede superar el límite
            # importe ilegible: la regla SÍ aplica (no se adivina a la baja)
        elif not (a.get("currency") and com.currency and com.currency != a["currency"]):
            if com.amount <= float(a["over"]):
                return False                 # misma moneda (o sin moneda declarada) y por debajo del límite
            # moneda distinta: no se puede comparar → la regla aplica
    ra = rule.get("recipients_allowed")
    if ra:
        if not com:
            return False
        from app.security.commitments import _recip_ok
        if com.recipients and all(_recip_ok(r, ra) for r in com.recipients):
            return False
    de = rule.get("domains_except")
    if de:
        from urllib.parse import urlparse
        host = (urlparse(str(args.get("url") or "")).hostname or "").lower()
        if host and any(host == d or host.endswith("." + d) for d in de):
            return False
    p = _path_of(args)
    if rule.get("paths_inside"):
        if p is None or not _glob_ok(p, rule["paths_inside"]):
            return False
    if rule.get("paths_outside"):
        if p is not None and _glob_ok(p, rule["paths_outside"]):
            return False
    return True


def verdict(rules: list[dict], tool: str, args: dict | None, now: datetime | None = None) -> tuple[str | None, str]:
    """(acción más estricta entre las reglas que aplican, texto de la regla). «allow» no se devuelve: no amplía nada."""
    best, why = None, ""
    for r in rules or []:
        if r.get("enabled", True) is False:
            continue
        cr = r.get("rule") or r
        if cr.get("action") in ("deny", "ask") and applies(cr, tool, args, now) and _ORDEN[cr["action"]] > _ORDEN[best]:
            best, why = cr["action"], f"regla «{str(r.get('text') or '')[:120]}»"
    return best, why


# ── conflictos ─────────────────────────────────────────────────────────────────────────────────────
def _expand(targets: list[str]) -> set[str]:
    out = set()
    for x in targets:
        if x == "commitment:*":
            out |= {"commitment:send", "commitment:publish", "commitment:pay", "commitment:book", "commitment:quote"}
        else:
            out.add(x)
    return out


def _minutos(w: dict | None) -> set[int]:
    """Conjunto de horas (0..167) de la semana en que aplica la ventana (resolución de 15 min agrupada por hora: suficiente para solapes)."""
    if not w:
        return set(range(7 * 24 * 4))
    out = set()
    for d in range(7):
        for q in range(24 * 4):
            dt = datetime(2026, 11, 16 + d, q // 4, (q % 4) * 15)           # 16-11-2026 es lunes
            if _en_ventana(w, dt):
                out.add(d * 96 + q)
    return out


def conflicts(new: dict, existing: list[dict], decl_tools: dict | None = None) -> tuple[list[str], list[str]]:
    """(conflictos que impiden activar, avisos). Conflicto: permitir lo que otra regla (o policy.yaml) bloquea o pide, solapando en
    objetivo y franja. Aviso: duplicado o redundante (una regla más estricta ya lo cubre)."""
    cf, warn = [], []
    tn = _expand(new.get("targets") or [])
    mn = _minutos(new.get("when"))
    for e in existing or []:
        er = e.get("rule") or e
        if e.get("enabled", True) is False:
            continue
        te = _expand(er.get("targets") or [])
        comun = tn & te
        if not comun or not (mn & _minutos(er.get("when"))):
            continue
        txt = str(e.get("text") or er)[:120]
        a, b = new.get("action"), er.get("action")
        if {a, b} & {"allow"} and a != b:
            cf.append(f"contradice «{txt}»: una permite y la otra {'bloquea' if 'deny' in (a, b) else 'pide confirmación'} ({', '.join(sorted(comun))})")
        elif {k: v for k, v in new.items() if k != "action"} == {k: v for k, v in er.items() if k != "action"} and a == b:
            warn.append(f"ya existe una regla igual: «{txt}»")
        elif _ORDEN[b] > _ORDEN[a] and not er.get("when") and not any(er.get(k) for k in ("amount_over", "recipients_allowed", "domains_except", "paths_inside", "paths_outside")):
            warn.append(f"redundante: «{txt}» ya es más estricta para {', '.join(sorted(comun))}")
    for x in tn:
        if x.startswith("commitment:"):
            continue
        r = (decl_tools or {}).get(x)
        accion = r if isinstance(r, str) else (r or {}).get("action") if isinstance(r, dict) else None
        if new.get("action") == "allow" and accion in ("deny", "ask"):
            cf.append(f"contradice policy.yaml ({x}: {accion})")
    return cf, warn


# ── almacén ─────────────────────────────────────────────────────────────────────────────────────────
class RuleError(Exception):
    pass


class RuleStore:
    """Reglas activadas por la persona (`<datos>/plain_rules.json`), con la traducción que confirmó y su huella."""

    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.path = self.dir / "plain_rules.json"
        self._lock = threading.Lock()

    def list(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in d.get("rules", []) if isinstance(r, dict) and isinstance(r.get("rule"), dict)]
        except (OSError, ValueError, AttributeError):
            return []

    def active(self) -> list[dict]:
        return [r for r in self.list() if r.get("enabled", True)]

    def _save(self, rules: list[dict]) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, {"version": 1, "rules": rules}, ensure_ascii=False, indent=1)

    def add(self, text: str, shown_fp: str, decl_tools: dict | None = None, *, approved_by: str, via: str) -> dict:
        """Activa la regla SOLO si la traducción que se confirma es la que se mostró (huella) y no hay conflictos."""
        if approved_by != "human" or via not in ("ui", "api"):
            raise RuleError("una regla solo la activa una persona desde la interfaz")
        c = compile_rule(text)
        if not c.ok:
            raise RuleError(c.clarify)
        if c.fingerprint != shown_fp:
            raise RuleError("la traducción cambió desde que se mostró: revísala otra vez")
        with self._lock:
            rules = self.list()
            cf, _ = conflicts(c.rule, rules, decl_tools)
            if cf:
                raise RuleError("; ".join(cf))
            item = {"id": uuid.uuid4().hex[:10], "text": c.text, "lang": c.lang, "rule": c.rule, "translation": c.translation,
                    "fingerprint": c.fingerprint, "enabled": True, "created_at": round(time.time(), 3)}
            rules.append(item)
            self._save(rules)
        return item

    def remove(self, rid: str) -> bool:
        with self._lock:
            rules = self.list()
            nuevas = [r for r in rules if r.get("id") != rid]
            if len(nuevas) == len(rules):
                return False
            self._save(nuevas)
            return True

    def set_enabled(self, rid: str, enabled: bool) -> bool:
        with self._lock:
            rules = self.list()
            hit = False
            for r in rules:
                if r.get("id") == rid:
                    r["enabled"], hit = bool(enabled), True
            if hit:
                self._save(rules)
            return hit


def examples(rule: dict) -> list[dict]:
    """Casos de prueba que acompañan a cada regla (lo que bloquearía y lo que no) para enseñarlos antes de activar."""
    out = []
    ejemplos = {
        "commitment:send": ("mcp__mail__send_email", {"to": "cliente@ejemplo.com", "subject": "Hola", "body": "…"}),
        "commitment:quote": ("mcp__crm__send_quote", {"to": "cliente@ejemplo.com", "amount": "1200", "currency": "EUR"}),
        "commitment:pay": ("mcp__bank__create_payment", {"payee": "proveedor@ejemplo.com", "amount": "250", "currency": "EUR"}),
        "commitment:publish": ("mcp__social__publish_post", {"text": "…"}),
        "commitment:book": ("mcp__agenda__create_booking", {"attendees": ["ana@ejemplo.com"], "amount": "40", "currency": "EUR"}),
        "delete": ("delete", {"path": "notas/viejo.md"}), "run_command": ("run_command", {"command": "ls"}),
        "fetch_url": ("fetch_url", {"url": "https://ejemplo.com/"}), "web_search": ("web_search", {"query": "x"}),
        "write_file": ("write_file", {"path": "src/a.py", "content": "x"}), "edit_file": ("edit_file", {"path": "src/a.py"}),
        "apply_patch": ("apply_patch", {"path": "src/a.py"}), "move": ("move", {"src": "a", "dst": "b"}),
    }
    for x in sorted(_expand(rule.get("targets") or [])):
        if x in ejemplos:
            tool, args = ejemplos[x]
            out.append({"tool": tool, "args": args, "applies_now": applies(rule, tool, args)})
    return out[:6]
