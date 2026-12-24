"""agent/task_intent.py — 16-dic: qué pide el usuario ANTES de ejecutar (responder, crear un archivo, editar uno o tarea abierta).

Problemas que resuelve (prueba real de Pau, 16-dic):
  · una consulta normal acababa con un archivo creado que nadie pidió;
  · «créame un archivo …» devolvía el código en el chat y no creaba nada;
  · cada modelo improvisaba el orden de los pasos.

Contrato:
  · `classify(texto)` es determinista, local y sin modelo (regex en es/en/ca y señales comunes de fr/de). Devuelve `Intent`.
  · `answer` RETIRA las herramientas que escriben archivos (`restrict_tools`): la consulta no puede crear nada por su cuenta. Solo se
    elige con señales claras (pregunta directa o «en el chat / sin archivo»); en la duda es `open` y no se recorta nada.
  · `create_file` exige cerrar con un archivo creado de verdad: `finish_nudge` devuelve un recordatorio (una vez por tarea) si el
    modelo termina con texto sin ninguna escritura correcta.
  · Cada tipo trae su plan de pasos (`plan_for`) y su capa de sistema versionada en backend/prompts/tarea.*.md (P52).
  · Nada de esto concede permisos: las escrituras siguen pasando por el pipeline de permisos y el Workspace.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field

KINDS = ("answer", "create_file", "edit_file", "open")

# Herramientas que crean o cambian archivos (las de memoria no: no tocan la carpeta de trabajo).
WRITE_TOOLS = frozenset({"write_file", "edit_file", "apply_patch", "copy", "move", "delete", "create_document", "edit_document",
                         "create_presentation", "artifact_create", "artifact_patch", "artifact_export", "generate_image",
                         "env_create_blueprint", "env_patch_section"})
# Las que cuentan como «archivo entregado» para una petición de crear archivo.
CREATE_TOOLS = frozenset({"write_file", "create_document", "create_presentation", "artifact_create", "artifact_export",
                          "generate_image", "copy", "env_create_blueprint"})

PROMPT_IDS = {"answer": "tarea.responder", "create_file": "tarea.crear_archivo", "edit_file": "tarea.editar_archivo",
              "open": "tarea.abierta"}

# Pasos visibles por tipo de tarea (clave i18n + texto de respaldo en español).
PLANS = {
    "answer": ("Entender la pregunta", "Consultar lo necesario", "Responder en el chat"),
    "create_file": ("Entender qué archivo se pide", "Decidir nombre y formato", "Crear el archivo", "Comprobar el resultado",
                    "Resumir qué se ha creado"),
    "edit_file": ("Leer el archivo", "Aplicar el cambio", "Comprobar el resultado", "Resumir los cambios"),
    "open": ("Entender la tarea", "Hacer los pasos necesarios", "Responder"),
}


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", t.lower()).strip()


_EXT = r"(?:html?|css|js|jsx|ts|tsx|py|md|txt|json|csv|tsv|docx?|xlsx?|pptx?|pdf|svg|ya?ml|toml|sh|sql|xml|ipynb|java|c|cpp|go|rs|rb|php)"
_FILE_NAME = re.compile(rf"\b[\w\-]+\.{_EXT}\b")
_FILE_NOUN = re.compile(
    r"\b(archivo|archivos|fichero|ficheros|documento|doc|docx|word|pdf|excel|xlsx|hoja de calculo|csv|presentacion|pptx|powerpoint|"
    r"diapositivas|pagina web|paginas web|web|landing|sitio web|html|script|plantilla|informe|"
    r"file|files|document|spreadsheet|presentation|slides|webpage|website|web page|template|report|"
    r"fitxer|fitxers|arxiu|arxius|pagina|full de calcul|presentacio|plantilla|"
    r"fichier|datei|dokument)\b")
_TO_FILE = re.compile(r"\b(en|a|dentro de|como|in|into|to|as|dans|in einer?)\s+(un|una|el|la|a|an|the|le|fitxer|archivo|file)?\s*"
                      r"(archivo|fichero|documento|file|document|fitxer|arxiu|fichier|datei)\b|\bguarda(lo|la|los|me)?\b|\bdesca(rga|rgalo)\b|"
                      r"\bsave (it|this|that)\b|\bdesa(-ho)?\b")
_CREATE = re.compile(
    r"\b(crea|creame|crealo|creala|crear|creas|creeme|haz|hazme|hacer|haces|genera|generame|generar|escribe|escribeme|escribir|redacta|"
    r"redactame|prepara|preparame|monta|montame|construye|construyeme|disena|disename|programa|programame|exporta|exportame|guarda|"
    r"create|make|generate|write|build|draft|design|code up|save|export|"
    r"crea'?m|fes|fes-me|fesme|genera'?m|escriu|escriu-me|redacta'?m|prepara'?m|dissenya|desa|"
    r"cree|creez|genere|ecris|erstelle|erstell|schreibe|generiere)\b")
_EDIT = re.compile(
    r"\b(edita|editalo|editar|modifica|modificalo|modificar|cambia|cambialo|cambiar|corrige|corrigelo|arregla|arreglalo|actualiza|"
    r"actualizalo|reescribe|anade|agrega|quita|elimina|renombra|"
    r"edit|modify|change|fix|update|rewrite|add|remove|rename|refactor|"
    r"edita'?l|modifica'?l|canvia|corregeix|arregla'?l|actualitza|afegeix|treu|"
    r"modifie|corrige|andere|aendere|bearbeite)\b")
_EDIT_REF = re.compile(r"\b(el|la|este|esta|ese|esa|mi|the|this|that|my|aquest|aquesta|el meu|la meva)\s+(archivo|fichero|documento|"
                       r"codigo|script|pagina|web|html|informe|file|document|code|page|fitxer|arxiu|codi|pagina)\b")
_NO_FILE = re.compile(r"\b(en el chat|aqui en el chat|por el chat|sin (crear )?(ningun )?archivo|no (crees|generes|hagas|guardes) "
                      r"(ningun |un |el )?(archivo|fichero)|solo (el )?(texto|codigo)|in (the )?chat|no file|don'?t (create|save|write) "
                      r"(a |any )?file|without (a |any )?file|al xat|sense (cap )?fitxer|no (creis|facis) (cap )?fitxer)\b")
_QUESTION_START = re.compile(
    r"^(que|qu[eé]|como|cual|cuales|cuando|donde|quien|quienes|por que|porque|cuanto|cuantos|cuanta|es|son|hay|existe|"
    r"what|how|why|which|when|where|who|whom|whose|is|are|does|did|should|would|"
    r"que|com|quin|quina|quins|quan|on|per que|quant|"
    r"pourquoi|comment|quel|quelle|was|wie|warum|welche)\b")
_POLITE = re.compile(r"^(puedes|podrias|me puedes|me podrias|seria posible|can you|could you|would you|please|por favor|pots|podries|"
                     r"em pots|peux-tu|pourrais-tu|kannst du)\b")
_SHOW = re.compile(r"\b(muestrame|ensename|dame|pasame|explica|explicame|show me|give me|explain|tell me|ensenya'?m|dona'?m|explica'?m)\b")


@dataclass
class Intent:
    kind: str = "open"
    confidence: float = 0.4
    reason: str = ""
    signals: list[str] = field(default_factory=list)

    filename: str = ""
    extensions: tuple[str, ...] = ()

    def as_event(self) -> dict:
        return {"type": "intent", "kind": self.kind, "confidence": round(self.confidence, 2), "reason": self.reason,
                "label_key": f"intent.{self.kind}", "plan": plan_for(self.kind)}

    def as_dict(self) -> dict:
        return asdict(self)


_FORMATS = (
    (r"pdf", ("pdf",)), (r"excel|xlsx|hoja de calculo", ("xlsx",)),
    (r"powerpoint|pptx", ("pptx",)), (r"word|docx", ("docx",)),
    (r"csv", ("csv",)), (r"html|web|website|landing", ("html", "htm")),
)


# En Code, «hay un fallo en X, arréglalo» empieza como una pregunta pero pide un cambio.
_CODE_ACTION = re.compile(
    r"\b(arregl|correg|corrig|solucion|resuelv|implement|integr|optimiz|mejor|migr|termin|continu|sig(?:ue|as)\b|ejecut|lanz|instal|compil|"
    r"pon(?:lo|la|le|me)?\b|haz|pas(?:a|ar) l[ao]s? (?:pruebas|tests)|anad|agreg|quit|cambi|modific|actualiz|crea|"
    r"fix|solve|implement|integrate|optimi[sz]e|improve|migrate|finish|continue|run\b|install|build|add\b|remove|change|update|refactor|"
    r"arregla|soluciona|afegeix|canvia|executa)")


def _for_code(intent: Intent, texto: str) -> Intent:
    """En Andromeda Code solo una pregunta clara retira las herramientas de escritura; en la duda se dejan y deciden los permisos."""
    if intent.kind != "answer" or intent.confidence >= 0.95:
        return intent
    t = _norm(texto)
    if "?" in t and not _CODE_ACTION.search(t) and not {"verbo_editar", "verbo_crear"} & set(intent.signals):
        return intent
    return Intent("open", 0.5, "en Code decide el permiso, no la forma de la frase", intent.signals)


def classify(texto: str, *, code: bool = False) -> Intent:
    intent = _classify(texto)
    if code:
        intent = _for_code(intent, texto)
    if intent.kind != "create_file":
        return intent
    t = _norm(texto)
    names = _FILE_NAME.findall(t)
    if len(names) == 1 and not re.search(r"\b(?:desde|a partir de|from|convierte|convert)\b", t):
        # No confundir la última palabra de un nombre con espacios con el nombre completo.
        quoted = re.findall(rf"[‘’“”\x22\x27`]([^‘’“”\x22\x27`/]+\.{_EXT})[‘’“”\x22\x27`]", t)
        intent.filename = quoted[0] if quoted else re.search(rf"[\w.-]+\.{_EXT}\b", t).group()
    else:
        formats = [ext for pattern, ext in _FORMATS if re.search(rf"\b(?:{pattern})\b", t)]
        if len(formats) == 1:
            intent.extensions = formats[0]
    return intent


def _classify(texto: str) -> Intent:
    """Intención de la última petición del usuario. Solo texto; nunca lanza."""
    t = _norm(texto)
    if not t:
        return Intent("open", 0.3, "vacío")
    t = re.sub(r"^[¿¡\s]+", "", t)
    first = re.sub(r"^[^a-z0-9]+", "", t[:400])
    sig: list[str] = []
    file_name = bool(_FILE_NAME.search(t))
    file_noun = bool(_FILE_NOUN.search(t))
    to_file = bool(_TO_FILE.search(t))
    create = bool(_CREATE.search(t))
    edit = bool(_EDIT.search(t))
    question = bool(_QUESTION_START.match(first)) and not _POLITE.match(first)
    for k, v in (("nombre_archivo", file_name), ("sustantivo_archivo", file_noun), ("a_archivo", to_file),
                 ("verbo_crear", create), ("verbo_editar", edit), ("pregunta", question)):
        if v:
            sig.append(k)
    if re.search(r"\b(?:no uses herramientas|sin usar herramientas|sin herramientas(?=\s*(?:$|[.,:!?]))|do not use tools|without tools|no facis servir eines)\b", t):
        return Intent("answer", 1.0, "respuesta sin herramientas", sig + ["sin_herramientas"])
    if _NO_FILE.search(t):
        return Intent("answer", 0.95, "pide la respuesta en el chat / sin archivo", sig + ["sin_archivo"])
    if re.match(r"^(?:(?:me puedes|puedes|podrias|can you|please|por favor) )?(?:explica(?:me|rme|r)?|ensename|dime|explain|show me) (?:como|how)\b", first) and not re.search(
            r"\b(?:y|and) (?:crea(?:lo|me)?|guarda(?:lo)?|genera(?:lo)?|save|create)\b", t):
        return Intent("answer", 0.95, "solicita instrucciones", sig)
    if question and not to_file:
        # «¿cómo creo un CSV con pandas?» es una pregunta aunque lleve «crear» y «csv»
        return Intent("answer", 0.85, "pregunta directa", sig)
    if edit and (file_name or _EDIT_REF.search(t)) and not (create and to_file):
        return Intent("edit_file", 0.85, "editar un archivo concreto", sig)
    if file_noun and re.search(r"\b(?:quiero|necesito|dame|pasame|i want|i need)\b", first) and re.search(r"\b(?:descargable|para descargar|downloadable)\b", t):
        return Intent("create_file", 0.9, "solicita una descarga", sig)
    if to_file or (create and (file_name or file_noun)):
        return Intent("create_file", 0.9 if (to_file or file_name) else 0.8, "pide crear un archivo", sig)
    if not to_file and not file_name and not file_noun and not edit and re.match(
            r"^(?:hazme (?:un |una )?(?:resumen|lista|comparativa)|ayudame a preparar|aconsejame|resume|resumeme)\b", first):
        return Intent("answer", 0.85, "consulta conversacional", sig)
    if _SHOW.search(t) and not create:
        return Intent("answer", 0.75, "pide ver o explicar algo", sig)
    if t.endswith("?") and not create and not edit:
        return Intent("answer", 0.7, "pregunta", sig)
    return Intent("open", 0.4, "sin señales claras", sig)


def plan_for(kind: str) -> list[dict]:
    pasos = PLANS.get(kind) or PLANS["open"]
    return [{"key": f"intent.step.{kind}.{i}", "text": txt, "status": "pending"} for i, txt in enumerate(pasos, 1)]


def system_layer(intent: Intent) -> str:
    """Capa de sistema (estructura de pasos por tipo de tarea). Texto versionado en backend/prompts/ (P52)."""
    from app.observability import prompt_versions as prompts
    return prompts.text(PROMPT_IDS.get(intent.kind, "tarea.abierta"))


def restrict_tools(intent: Intent, only: set[str] | None, available: set[str] | list[str]) -> set[str] | None:
    """Para `answer` se quitan las herramientas que escriben archivos. Si nada cambia, devuelve `only` tal cual."""
    if intent.kind != "answer":
        return only
    base = set(only) if only is not None else set(available)
    quitar = base & WRITE_TOOLS
    if not quitar:
        return only
    return base - WRITE_TOOLS


def file_created(events: list[dict], intent: Intent | None = None, workspace=None) -> bool:
    """Comprueba el destino registrado y, si está disponible, el archivo en disco."""
    comandos = [{"type": "output_created", "path": p} for e in events or [] if e.get("type") == "tool" and e.get("ok") is True
                and e.get("name") == "run_command" for p in e.get("images") or ()]          # imagen nueva hecha con un comando: también cuenta
    for e in [*(events or []), *comandos]:
        if e.get("type") == "output_created":
            if e.get("op") == "edited" or e.get("artifact"):            # retocar algo que ya estaba no es crearlo; el artefacto cuenta por su herramienta
                continue
            path = e.get("path")
        elif e.get("type") == "tool" and e.get("ok") is True and e.get("name") in CREATE_TOOLS:
            args = e.get("args") or {}
            path = args.get("dst") or args.get("path")
        else:
            continue
        if not path:
            if workspace is None and not (intent and (intent.filename or intent.extensions)):
                return True
            continue
        name = _norm(str(path).split("/")[-1])
        if intent and intent.filename and name != intent.filename:
            continue
        if intent and intent.extensions and not name.endswith(tuple("." + x for x in intent.extensions)):
            continue
        if workspace is not None and not workspace.has_output(str(path)):
            continue
        return True
    return False


def finish_nudge(intent: Intent | None, events: list[dict], available: set[str] | list[str] | None = None, workspace=None) -> str:
    """Recordatorio si se pidió un archivo y el modelo quiere terminar sin crearlo ('' si no hace falta)."""
    if intent is None or intent.kind != "create_file" or file_created(events, intent, workspace):
        return ""
    if available is not None and not (set(available) & CREATE_TOOLS):
        return ""                                   # sin herramientas de escritura no se le puede pedir (p. ej. modelo «solo chat»)
    from app.observability import prompt_versions as prompts
    hint = intent.filename or " / ".join(intent.extensions)
    return prompts.text("tarea.cierre_sin_archivo") + (f" Destino solicitado: {hint}." if hint else "")


def recover_html(intent: Intent | None, text: str) -> dict | None:
    """Recupera un HTML inequívoco de una respuesta sin llamada a herramientas."""
    if intent is None or intent.kind != "create_file":
        return None
    filename = intent.filename
    if filename:
        if not re.fullmatch(r"[a-z0-9][a-z0-9 ._-]*\.html?", filename, re.I):
            return None
    elif set(intent.extensions) == {"html", "htm"}:
        filename = "index.html"
    else:
        return None
    blocks = list(re.finditer(r"(?ms)^ {0,3}```([^\n`]*)\n(.*?)^ {0,3}```[ \t]*(?=\n|$)", text or ""))
    if len(blocks) != 1 or (text or "").count("```") != 2 or blocks[0].group(1).strip().lower() not in ("html", "htm"):
        return None
    content = blocks[0].group(2).strip()
    if not re.match(r"(?is)^(?:<!doctype\s+html[^>]*>\s*)?<html\b", content) or not re.search(r"(?is)</html>\s*$", content):
        return None
    return {"path": filename, "content": content + "\n", "overwrite": False}


def from_extra(extra: dict | None) -> Intent | None:
    v = (extra or {}).get("task_intent")
    if isinstance(v, Intent):
        return v
    if isinstance(v, dict) and v.get("kind") in KINDS:
        return Intent(v["kind"], float(v.get("confidence") or 0), str(v.get("reason") or ""), list(v.get("signals") or []),
                      str(v.get("filename") or ""), tuple(v.get("extensions") or ()))
    return None
