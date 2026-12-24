"""
structure.py — Memoria organizada como la de Claude.

El perfil guarda datos sueltos por tema ("gustos:azul", "nombre", "nota:x"). Aquí
se agrupan en secciones y "archivos" legibles, cada uno con resumen y fecha:

    Tú        → Preferencias, Perfil
    Temas     → Gustos, Favoritos, Objetivos, Tecnología, Rutina
    Áreas     → Proyectos
    Personas  → una ficha por persona mencionada
    Notas     → lo que el usuario pidió recordar explícitamente

También: clasificación de temas sensibles (salud, religión, política,
orientación) para el interruptor "Incluir temas sensibles", y búsqueda en
conversaciones anteriores para "Buscar y consultar conversaciones".
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

# tema → (sección, archivo)
_MAPA = {
    "idioma": ("tu", "preferencias"), "estilo": ("tu", "preferencias"),
    "preferencia": ("tu", "preferencias"),
    "nombre": ("tu", "perfil"), "edad": ("tu", "perfil"), "ubicacion": ("tu", "perfil"),
    "profesion": ("tu", "perfil"), "empresa": ("tu", "perfil"), "estudios": ("tu", "perfil"),
    "nivel": ("tu", "perfil"),
    "gustos": ("temas", "gustos"), "disgustos": ("temas", "gustos"),
    "favoritos": ("temas", "favoritos"), "objetivo": ("temas", "objetivos"),
    "stack": ("temas", "tecnologia"), "hardware": ("temas", "tecnologia"),
    "horario": ("temas", "rutina"),
    "proyecto": ("areas", "proyectos"),
    "persona": ("personas", None), "nota": ("notas", "notas"),
    "perfil": ("tu", "perfil"),
}

# Tema base con el que se guardan los datos de un archivo reescrito entero.
BASE_DE_ARCHIVO = {"preferencias": "preferencia", "perfil": "perfil", "gustos": "gustos",
                   "favoritos": "favoritos", "objetivos": "objetivo", "tecnologia": "stack",
                   "rutina": "horario", "proyectos": "proyecto", "notas": "nota"}
SECCIONES = ["tu", "temas", "areas", "personas", "notas"]

# Temas sensibles (salud, religión, política, orientación sexual, cuerpo). F34: antes eran PALABRAS SUELTAS
# («peso», «partido», «derecha», «trans») y marcaban «el peso del modelo es 4 GB» o «gira a la derecha», con
# lo que, con el interruptor apagado, se borraban recuerdos útiles. Ahora son FRASES: algo dicho sobre uno
# mismo (primera persona) o una condición/creencia nombrada con su contexto.
_YO = r"(?:tengo|padezco|sufro(?:\s+de)?|me\s+(?:han\s+)?diagnostic\w+(?:\s+de)?|estoy\s+(?:en\s+tratamiento\s+(?:de|por)|diagnosticad[oa]\s+de)|i\s+(?:have|suffer\s+from|was\s+diagnosed\s+with)|tinc|pateixo|em\s+(?:van\s+)?diagnostic\w+)"
_COND = (r"(?:diabetes|c[aá]ncer|c[aà]ncer|ansiedad|ansietat|depresi[oó]n?|depressi[oó]|asma|epilepsia|migra[ñn]as?|cr[oó]nic\w+|"
         r"tdah|adhd|autismo|bipolar\w*|esquizofrenia|hipertensi[oó]n|colesterol\s+alto|anxiety|depression|cancer|"
         r"enfermedad\s+\w+|trastorno\s+\w+)")
_SENSIBLE = re.compile(
    r"\b(?:"
    # salud: condición propia, tratamiento, terapia, embarazo
    + _YO + r"\s+(?:una?\s+|un\s+|la\s+|de\s+|an?\s+)?" + _COND +
    r"|mi\s+(?:diagn[oó]stico|enfermedad|medicaci[oó]n|tratamiento|terapia|psic[oó]log[oa]|psiquiatra|terapeuta|therapist|diagnosis|medication)"
    r"|(?:tomo|estoy\s+tomando|i\s+take|i'm\s+taking)\s+(?:pastillas|medicaci[oó]n|antidepresivos?|ansiol[ií]ticos?|medication|antidepressants?)"
    r"|(?:voy|vaig|i\s+go)\s+(?:a|al|to)\s+(?:terapia|psic[oó]log[oa]|psiquiatra|therapy|a\s+terapia)"
    r"|estoy\s+embarazada|estic\s+embarassada|i'?m\s+pregnant|estoy\s+enferm[oa]"
    # cuerpo / dieta personal
    r"|(?:quiero|necesito|intento|estoy\s+intentando|me\s+gustar[ií]a)\s+(?:adelgazar|bajar\s+de\s+peso|perder\s+peso|engordar|hacer\s+dieta)"
    r"|(?:i\s+want\s+to|i'?m\s+trying\s+to)\s+(?:lose\s+weight|diet)"
    r"|mi\s+peso\s+(?:es|son|actual|ideal)|mi\s+dieta|estoy\s+a\s+dieta|i'?m\s+on\s+a\s+diet"
    # religión
    r"|(?:soy|me\s+considero|sóc|i\s+am|i'?m)\s+(?:an?\s+)?(?:cat[oó]lic\w*|musulm[aá]n\w*|jud[ií]\w*|ateo|atea|agn[oó]stic\w*|cristian\w*|budista|hind[uú]|protestante|testigo\s+de\s+jehov[aá]|"
    r"catholic|muslim|jewish|atheist|agnostic|christian|buddhist|hindu)"
    r"|mi\s+religi[oó]n|creo\s+en\s+dios|no\s+creo\s+en\s+dios|practico\s+(?:el\s+)?(?:islam|catolicismo|judaismo|budismo)"
    # política
    r"|(?:voto|vot[eé]|votar[eé]|votaré)\s+(?:a|por|al)\s+\w+|mi\s+(?:partido|voto|ideolog[ií]a)(?:\s+pol[ií]tic[oa])?"
    r"|(?:soy|me\s+considero|i\s+am|i'?m)\s+(?:de\s+)?(?:izquierdas?|derechas?|comunista|socialista|conservador\w*|liberal|facha|progre|"
    r"leftist|conservative|republican|democrat|libertarian)"
    r"|simpatizo\s+con\s+(?:el|la|los|las)?\s*(?:pp|psoe|vox|podemos|erc|junts|cup|partido)"
    # orientación / identidad
    r"|(?:soy|me\s+considero|sóc|i\s+am|i'?m)\s+(?:gay|lesbiana|bisexual|asexual|pansexual|transexual|transg[eé]nero|trans|no\s+binari[oa]|non-?binary|queer|heterosexual)\b"
    r"|mi\s+orientaci[oó]n\s+sexual|my\s+sexual\s+orientation"
    r")",
    re.IGNORECASE)


# Los datos guardados los redacta el extractor en TERCERA persona («Tiene diabetes», «Es católico»), pero el detector de
# arriba solo reconocía la primera («tengo diabetes», «soy católico»). Esto cubre la tercera persona y categorías que no
# dependen del sujeto (legal, sindicato, discapacidad, adicciones, autolesión, trastornos alimentarios, abuso, origen étnico).
# Sigue siendo por FRASES: «tiene 20 años», «el peso del modelo» o «gira a la derecha» no se marcan.
_ELLA = r"(?:tiene|padece|sufre(?:\s+de)?|le\s+(?:han\s+)?diagnostic\w+(?:\s+de)?|est[aá]\s+diagnosticad[oa]\s+de|has|suffers\s+from|was\s+diagnosed\s+with|t[eé]|pateix|t[eé]\s+diagnosticat\w*\s+de)"
_SENSIBLE_3 = re.compile(
    r"\b(?:"
    + _ELLA + r"\s+(?:una?\s+|un\s+|la\s+|de\s+|an?\s+)?" + _COND +
    r"|(?:toma|takes|pren)\s+(?:pastillas|medicaci[oó]n|antidepresivos?|ansiol[ií]ticos?|insulina|medication|antidepressants?|insulin)"
    r"|su\s+(?:enfermedad|medicaci[oó]n|terapia|psic[oó]log[oa]|psiquiatra|terapeuta)|su\s+tratamiento\s+m[eé]dico|su\s+diagn[oó]stico\s+(?:es|fue|m[eé]dico|reciente)"
    r"|(?:pateix|t[eé])\s+(?:de\s+)?(?:diabetis|c[aà]ncer|ansietat|depressi[oó]|migranyes|epil[eè]psia|asma)"
    r"|(?:est[aá]|va|va\s+a|is\s+in|goes\s+to)\s+(?:en\s+|a\s+|al\s+)?(?:terapia|tratamiento|psic[oó]log[oa]|psiquiatra|therapy)"
    r"|est[aá]\s+(?:embarazada|enferm[oa])|is\s+pregnant|est[aà]\s+embarassada"
    r"|(?:es|se\s+considera|is|[eé]s)\s+(?:an?\s+)?(?:cat[oó]lic\w*|musulm[aá]n\w*|jud[ií]\w*|ateo|atea|agn[oó]stic\w*|cristian\w*|budista|hind[uú]|protestante|"
    r"testigo\s+de\s+jehov[aá]|catholic|muslim|jewish|atheist|agnostic|christian|buddhist|hindu|ateu|cristi\w+|mus\w+lm\w+)"
    r"|practica\s+(?:el\s+)?(?:islam|catolicismo|judaismo|budismo)|su\s+religi[oó]n\s+(?:es|le|no|lo)\b"
    r"|(?:vota|votar[aá]|vot[oó]|votes|voted)\s+(?:a|por|al|for)\s+\w+|su\s+partido\s+pol[ií]tic[oa]|su\s+(?:voto|ideolog[ií]a)\s+(?:pol[ií]tic\w+|es)\b"
    r"|(?:es|se\s+considera|is|[eé]s)\s+(?:de\s+)?(?:izquierdas?|derechas?|comunista|socialista|conservador\w*|facha|progre|"
    r"leftist|conservative|republican|democrat|libertarian)"
    r"|simpatiza\s+con\s+(?:el|la|los|las)?\s*(?:pp|psoe|vox|podemos|erc|junts|cup|partido)"
    r"|(?:es|se\s+considera|is|[eé]s)\s+(?:gay|lesbiana|bisexual|asexual|pansexual|transexual|transg[eé]nero|trans|no\s+binari[oa]|non-?binary|queer|heterosexual)\b"
    r"|su\s+orientaci[oó]n\s+sexual|(?:his|her|their)\s+sexual\s+orientation"
    r")",
    re.IGNORECASE)

_SENSIBLE_EXTRA = re.compile(
    r"\b(?:"
    r"antecedentes\s+penales|criminal\s+record|condenad[oa]\s+por|(?:fue|ha\s+sido|was)\s+(?:detenid[oa]|arrest\w+)|tiene\s+una\s+(?:causa|denuncia)\s+\w+"
    r"|afiliad[oa]\s+a\s+(?:ccoo|ugt|cgt|un\s+sindicato|sindicat)|(?:es|soy)\s+(?:del\s+sindicato|sindicalista)|union\s+member|(?:trade\s+)?union\s+membership"
    r"|permiso\s+de\s+(?:residencia|trabajo)\s+(?:caduca|pendiente|en\s+tr[aá]mite)|solicit(?:a|ó|ante\s+de)\s+asilo|refugiad[oa]|sin\s+papeles|immigration\s+status|asylum\s+seeker|nie\s+en\s+tr[aá]mite"
    r"|discapacidad|discapacitad[oa]|minusval[ií]a|grado\s+de\s+discapacidad|(?:has\s+a|with\s+a)\s+disability"
    r"|alcoholismo|alcoh[oó]lic[oa]|adicci[oó]n\s+(?:a|al|a\s+la)\s+\w+|es\s+adict[oa]|sobri[oa]\s+desde|en\s+recuperaci[oó]n|in\s+recovery|addiction\s+to"
    r"|suicid\w+|autolesi\w+|self-?harm"
    r"|trastorno\s+(?:alimentari[oa]|de\s+la\s+conducta\s+alimentaria)|anorexi\w+|bulimi\w+|eating\s+disorder"
    r"|abuso\s+(?:sexual|f[ií]sico|infantil)|maltrato\s+(?:f[ií]sico|machista)|v[ií]ctima\s+de\s+(?:abuso|maltrato|violencia|acoso)|victim\s+of\s+(?:abuse|violence|harassment)"
    r"|de\s+etnia\s+\w+|origen\s+(?:gitano|rom[ií])|su\s+etnia|su\s+raza"
    r")",
    re.IGNORECASE)


def es_sensible(texto: str) -> bool:
    """¿Habla el texto de salud, cuerpo, religión, política, orientación, legal, sindicato, discapacidad, adicciones…?
    (frases, no palabras; primera y tercera persona)."""
    t = texto or ""
    return bool(_SENSIBLE.search(t) or _SENSIBLE_3.search(t) or _SENSIBLE_EXTRA.search(t))


def _base(topic: str) -> str:
    return topic.split(":", 1)[0]


def seccion_de(topic: str) -> tuple[str, str]:
    base = _base(topic)
    seccion, archivo = _MAPA.get(base, ("notas", "notas"))
    if seccion == "personas":
        partes = topic.split(":")
        archivo = "persona:" + (partes[1] if len(partes) > 1 and partes[1] else "sin-nombre")
    return seccion, archivo


def _ts(valor) -> float:
    """Fecha como número. El perfil guarda la general en ISO ('2026-09-26T08:01:14Z')
    y las de cada dato como número: convertirla sin más daba error 500."""
    if isinstance(valor, (int, float)):
        return float(valor)
    if isinstance(valor, str) and valor:
        from datetime import datetime
        try:
            return datetime.fromisoformat(valor.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def build(profile) -> dict:
    """Memoria agrupada en secciones → archivos → datos, con fecha por archivo."""
    datos = profile.get() if profile is not None else {}
    facts = datos.get("facts", {}) or {}
    meta = datos.get("meta", {}) or {}
    secciones = {s: {} for s in SECCIONES}
    for key, texto in facts.items():
        sec, arch = seccion_de(key)
        f = secciones[sec].setdefault(arch, {"id": arch, "facts": [], "updated": 0.0})
        f["facts"].append({"key": key, "text": texto, "sensitive": es_sensible(texto),
                           "origin": (datos.get("origin") or {}).get(key, "user")})
        f["updated"] = max(f["updated"], _ts(meta.get(key) or datos.get("updated_at")))
    salida = []
    for s in SECCIONES:
        archivos = sorted(secciones[s].values(), key=lambda a: -a["updated"])
        for a in archivos:
            a["summary"] = "; ".join(x["text"] for x in a["facts"])[:220]
            if a["id"].startswith("persona:"):
                a["name"] = a["id"].split(":", 1)[1].replace("-", " ").title()
        salida.append({"id": s, "files": archivos})
    return {"sections": salida, "manual": datos.get("manual", "")}


# ── Conversaciones anteriores ─────────────────────────────────────────────

_REMITE_PASADO = re.compile(
    r"\b(la otra vez|el otro d[ií]a|antes (hablamos|me dijiste|te dije)|te (dije|cont[eé]|pregunt[eé])|"
    r"me (dijiste|recomendaste|explicaste)|recuerdas|te acuerdas|hablamos de|en otra conversaci[oó]n|"
    r"last time|we (talked|discussed)|you (told|said|recommended)|i (told|asked) you|do you remember|"
    r"letztes mal|tu (m'as dit|te souviens)|上次|你还记得)\b",
    re.IGNORECASE)
_VACIAS = {"que", "los", "las", "una", "uno", "del", "por", "para", "con", "como", "este", "the",
           "and", "you", "dije", "dijo", "eso", "esto", "sea", "hay", "fue",
           "esta", "for", "that", "what", "dijiste", "otra",
           "vez", "recuerdas", "acuerdas", "hablamos", "sobre", "about"}


def _palabras(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-záéíóúñü0-9]{3,}", (t or "").lower()) if w not in _VACIAS}


def remite_a_conversaciones(prompt: str) -> bool:
    return bool(_REMITE_PASADO.search(prompt or ""))


def search_past_chats(ui_state_path: Path, prompt: str, *, excluir: list[str] | None = None,
                      k: int = 2, max_chars: int = 600) -> list[dict]:
    """Fragmentos de conversaciones anteriores relevantes para el mensaje.

    Busca por palabras en común entre el mensaje y cada intercambio (pregunta +
    respuesta), descartando la conversación actual.
    """
    try:
        convs = json.loads(ui_state_path.read_text(encoding="utf-8")).get("andromeda_conversations") or []
    except (OSError, ValueError, AttributeError):
        return []
    claves = _palabras(prompt)
    if not claves:
        return []
    excluir_set = {(e or "").strip()[:200] for e in (excluir or [])}
    candidatos = []
    for conv in convs:
        msgs = conv.get("messages") or []
        for i, m in enumerate(msgs):
            if m.get("role") != "user" or (m.get("content") or "").strip()[:200] in excluir_set:
                continue
            resp = next((x for x in msgs[i + 1:i + 2] if x.get("role") == "assistant"), None)
            texto = f"{m.get('content', '')} {resp.get('content', '') if resp else ''}"
            puntos = len(claves & _palabras(texto))
            # Con pocas palabras clave basta una coincidencia (la búsqueda solo se
            # activa cuando el usuario remite explícitamente a otra conversación).
            if puntos >= max(1, round(len(claves) * 0.4)):
                candidatos.append((puntos, {
                    "title": conv.get("title") or "",
                    "date": conv.get("createdAt") or "",
                    "user": (m.get("content") or "")[:250],
                    "assistant": (resp.get("content") if resp else "")[:max_chars],
                }))
    candidatos.sort(key=lambda c: -c[0])
    return [c for _, c in candidatos[:k]]


# ── Importar memoria de otro asistente ────────────────────────────────────

IMPORT_PROMPT = {
    "es": ("Escribe todo lo que recuerdas sobre mí de nuestras conversaciones: quién soy, "
           "a qué me dedico, mis preferencias sobre cómo responderme, mis proyectos, gustos, "
           "objetivos y personas importantes. Una línea por dato, empezando cada línea con "
           "«- ». Solo hechos, sin comentarios."),
    "en": ("Write everything you remember about me from our conversations: who I am, what I "
           "do, how I like you to respond, my projects, interests, goals and important people. "
           "One fact per line, each starting with \"- \". Facts only, no commentary."),
}


def parse_import(texto: str) -> list[str]:
    """Líneas de datos de un texto exportado por otro asistente."""
    lineas = []
    for l in (texto or "").splitlines():
        l = re.sub(r"^\s*([-*•·]|\d+[.)])\s*", "", l).strip()
        if 6 <= len(l) <= 400 and not l.endswith(":"):
            lineas.append(l)
    return lineas[:300]


def now() -> float:
    return time.time()



def fact_key(base: str, texto: str) -> str:
    """Clave estable de un dato: tema + hash corto del texto normalizado (F33).

    Antes era un «slug» del texto recortado a 48 caracteres y limitado a a-z/0-9/chino: dos datos que sólo
    diferían después del carácter 48 se sobrescribían, y un texto en ruso daba la clave vacía «gustos:».
    El hash no pierde información de ningún alfabeto y no colisiona por el recorte.
    """
    import hashlib
    import unicodedata
    n = unicodedata.normalize("NFKC", texto or "").casefold()
    n = re.sub(r"[\s]+", " ", n).strip(" \t\n.,;:!?¡¿")
    return f"{base}:{hashlib.sha1(n.encode('utf-8'), usedforsecurity=False).hexdigest()[:12]}"


def _slug(texto: str) -> str:           # compatibilidad: ya no se usa para claves nuevas
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", (texto or "").lower()).strip("-")[:48]


def file_lines(profile, seccion: str, archivo: str) -> list[str]:
    facts = (profile.get() or {}).get("facts", {}) or {}
    return [t for k, t in facts.items() if seccion_de(k) == (seccion, archivo)]


def replace_file(profile, seccion: str, archivo: str, lineas: list[str]) -> int:
    """Sustituye el contenido de un «archivo» de memoria por estas líneas, en UNA operación atómica (F33).

    Antes se borraba cada dato y se reinsertaba uno a uno (decenas de lecturas y escrituras): un fallo a mitad
    dejaba el archivo a medias. Ahora se calcula el resultado entero y se escribe de una vez.
    """
    base = ("persona:" + archivo.split(":", 1)[1]) if archivo.startswith("persona:") \
        else BASE_DE_ARCHIVO.get(archivo, "nota")
    quitar = [k for k in (profile.get() or {}).get("facts", {}) if seccion_de(k) == (seccion, archivo)]
    nuevos = {}
    for linea in lineas:
        linea = linea.strip()
        if linea:
            nuevos[fact_key(base, linea)] = linea[:500]
    profile.replace_facts(quitar, nuevos)
    return len(nuevos)


def edit_prompt(nombre: str, lineas: list[str], instruccion: str) -> str:
    """Prompt para que la IA local aplique un cambio descrito en lenguaje natural."""
    actual = "\n".join(f"- {l}" for l in lineas) or "(vacío)"
    return ("Mantienes la memoria que un asistente guarda sobre su usuario. Este es el "
            f"tema «{nombre}» tal y como está ahora:\n\n{actual}\n\n"
            f"El usuario pide este cambio: {instruccion}\n\n"
            "Devuelve SOLO el tema completo ya actualizado: una línea por dato, cada una "
            "empezando por «- ». Conserva lo que no se pide cambiar. Sin comentarios ni "
            "explicaciones. Si el usuario pide borrarlo todo, devuelve una sola línea «- (vacío)».")


def parse_edit(texto: str) -> list[str]:
    import re as _re
    texto = _re.sub(r"<think>.*?</think>", "", texto or "", flags=_re.S)
    salida = []
    for l in texto.splitlines():
        m = _re.match(r"^\s*[-*•]\s+(.+)$", l)
        if m and m.group(1).strip().lower() not in ("(vacío)", "(empty)", "vacío"):
            salida.append(m.group(1).strip())
    return salida
