"""
skills/loader.py — Andromeda Skills (paquetes de capacidad reutilizables).

Inspirado en Claude Agent Skills (Anthropic, oct. 2025): una skill es una
carpeta con un SKILL.md (frontmatter YAML + instrucciones) que el sistema
descubre automáticamente por su descripción, sin que el usuario tenga que
seleccionarla a mano. Solo el nombre y la descripción de cada skill viven en
memoria; el cuerpo completo se inyecta en el prompt únicamente cuando la
tarea coincide con esa skill.

Reutiliza el mismo motor BM25 del RAG (app/rag/bm25.py) para el matching por
descripción: no es nueva infraestructura, es el mismo índice aplicado a otro
tipo de documento. Cero dependencias nuevas, funciona 100% offline.

Formato (estándar abierto Agent Skills, ver skills/spec.py) de config/skills/<nombre>/SKILL.md:
    ---
    name: code-review
    description: Revisa cambios de código. Úsala cuando pidan revisar un diff o un PR.
    metadata:
      andromeda-triggers: pull request merge diff
      andromeda-specialists: software-engineering, verifier
    ---
    <instrucciones en markdown que se inyectan cuando la skill activa>
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app.rag.bm25 import BM25Index
from app.skills import spec

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()


_MIN_TERM_OVERLAP = 2       # términos del prompt que deben aparecer en la skill
_MIN_MARGIN_RATIO = 1.35    # margen del primero sobre el segundo cuando empatan

_MIN_CONTENT_TERMS = 3      # términos con contenido mínimos para considerar una skill
_STEM_LEN = 6               # longitud de raíz para tolerar plurales y conjugaciones

# Palabras vacías ES/EN: sin filtrarlas, cualquier frase hace match con cualquier
# skill por coincidencias de "de", "que", "the", "is"...
_STOPWORDS = frozenset("""
de la que el en y a los del se las por un para con no una su al lo como mas pero sus
le ya o este si porque esta entre cuando muy sin sobre tambien me hasta hay donde quien
desde todo nos durante todos uno les ni contra otros ese eso ante ellos e esto mi antes
algunos qué unos yo otro otras otra él tanto esa estos mucho quienes nada muchos cual sea
poco ella estar haber estas estaba estamos algunas algo nosotros mi tu te ti tus ellas
nosotras vosotros vosotras os mio mia tuyo suyo nuestro vuestro esos esas
the of and to in is it you that he was for on are as with his they i at be this have from
or one had by word but not what all were we when your can said there use an each which she
do how their if will up other about out many then them these so some her would make like
him into time has look two more write go see number no way could people my than first been
call who oil its now find long down day did get come made may part
esto esta este ese esa aquel cual cuales cuyo cuya donde cuando como porque
""".split())


def _stem(word: str) -> str:
    """Raíz aproximada por truncado.

    El español flexiona mucho ("redacta"/"redactar"/"redactando",
    "correo"/"correos"). Un stemmer completo sería otra dependencia; truncar a
    los primeros caracteres captura casi toda la variación con coste cero y
    es predecible, que aquí importa más que la precisión lingüística.
    """
    return word[:_STEM_LEN] if len(word) > _STEM_LEN else word


# Modo de la app (Andromeda Chat / Andromeda Code). Lo fija la ruta del chat o del agente con set_mode(); match() no ofrece
# skills que no declaran ese modo. Frontmatter: `metadata: {andromeda-modes: "chat, code"}` (sin el campo → ambos).
CURRENT_MODE: contextvars.ContextVar[str | None] = contextvars.ContextVar("andromeda_app_mode", default=None)
MODES = ("chat", "code")


def set_mode(mode: str | None) -> None:
    CURRENT_MODE.set(mode if mode in MODES else None)


_MODE_SPLIT = re.compile(r"[\s,;|\[\]'\"]+")


def parse_modes(raw) -> tuple[tuple[str, ...], list[str]]:
    """N41-007: `andromeda-modes` por TOKENS exactos («invalid-code» o «codecs» no son «code»). Campo ausente → ambos.
    Devuelve (modos válidos, valores desconocidos): quien llama decide cómo mostrarlos; nunca se rellena con «ambos»."""
    toks = [t for t in _MODE_SPLIT.split(str(raw or "").lower()) if t]
    if not toks:
        return MODES, []
    return tuple(m for m in MODES if m in toks), [t for t in toks if t not in MODES]


def skill_modes(sk) -> tuple[str, ...]:
    if getattr(sk, "plugin_modes", None):                # los modos que el usuario eligió para el plugin mandan
        return tuple(m for m in MODES if m in sk.plugin_modes)
    return parse_modes((getattr(sk, "metadata", None) or {}).get("andromeda-modes"))[0]


CURRENT_SCOPE: contextvars.ContextVar[str] = contextvars.ContextVar("andromeda_skill_scope", default="global")


def in_scope(sk) -> bool:
    """Una skill de un entorno solo existe en ese entorno; las globales, en todas partes."""
    return getattr(sk, "scope", "global") in ("global", CURRENT_SCOPE.get())


def _eligible(sk, mode: str | None) -> bool:
    return in_scope(sk) and (not mode or mode in skill_modes(sk))


_SLASH = re.compile(r"^\s*/([A-Za-z0-9][\w.-]*(?::[A-Za-z0-9][\w.-]*)?)(?:\s+(.*))?$", re.S)


class _State:
    """Catálogo publicado de golpe (N41-008): los lectores toman UNA referencia y ven siempre un catálogo completo y coherente."""
    __slots__ = ("skills", "errors", "index", "owners", "commons", "vocabulary", "qualified", "short_plugins")

    def __init__(self, skills=None, errors=None, index=None, qualified=None, short_plugins=None):
        self.skills: dict = skills if skills is not None else {}
        self.errors: list = errors if errors is not None else []
        self.index = index
        self.owners: dict = {}                            # caché por modo
        self.commons: dict = {}
        self.vocabulary: dict = {}
        self.qualified: dict = qualified if qualified is not None else {}          # «plugin:skill» → ids internos
        self.short_plugins: dict = short_plugins if short_plugins is not None else {}   # nombre corto → ids internos de plugins


def _skill_terms(st, sk):
    """Raíces por revisión de catálogo. Los cuerpos y las consultas no se guardan."""
    hit = st.vocabulary.get(sk.id)
    if hit is None:
        from app.rag.bm25 import _normalize
        hit = (_stems(_normalize(f"{sk.name} {sk.description} {sk.triggers}")), _stems(_normalize(sk.triggers)))
        st.vocabulary[sk.id] = hit
    return hit


def _ambiguous(scored: list) -> bool:
    """La primera y la segunda empatan en solapamiento y su score BM25 no se separa lo bastante: señal no concluyente."""
    return (len(scored) > 1 and scored[0][0] == scored[1][0] and scored[1][1] > 0
            and scored[0][1] / scored[1][1] < _MIN_MARGIN_RATIO)


def _stems(words) -> set:
    return {_stem(w) for w in words}


@dataclass
class Skill:
    id: str
    name: str
    description: str
    specialists: list[str] = field(default_factory=list)
    triggers: str = ""
    user_created: bool = False
    body: str = ""
    path: str = ""
    license: str = ""
    compatibility: str = ""
    metadata: dict = field(default_factory=dict)
    allowed_tools: list[str] = field(default_factory=list)      # sólo se MUESTRA; nunca concede permisos (§4.4)
    warnings: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    has_scripts: bool = False
    plugin: str = ""                                    # id del plugin que la trae («» = de fábrica o del usuario)
    plugin_modes: tuple = ()                            # modos elegidos para ese plugin
    non_triggers: list[str] = field(default_factory=list)       # 1.2: frases que la descartan en la activación automática
    required_tools: list[str] = field(default_factory=list)
    permissions: dict | None = None                     # 1.2: límites de sus scripts (spec.parse_permissions)
    scope: str = "global"                               # 1.2: «global» o el entorno al que pertenece (spec.SCOPES)


def _lenient_text(md: Path) -> str | None:
    """Plugins de terceros (formato de Claude): Claude acepta `name` distinto de la carpeta y descripciones largas; Andromeda
    exige el estándar. Para no perder esas skills se normaliza SOLO la copia en memoria: name = carpeta, descripción ≤ 1024."""
    import yaml as _yaml
    from app.platform_support.fastyaml import safe_load as _fast_safe_load
    try:
        raw = md.read_text(encoding="utf-8")
    except OSError:
        return None
    parts = raw.split("---", 2) if raw.startswith("---") else []
    if len(parts) != 3:
        return None
    try:
        meta = _fast_safe_load(parts[1]) or {}
    except Exception:                                       # noqa: BLE001
        return None
    if not isinstance(meta, dict):
        return None
    if meta.get("name") and meta["name"] != md.parent.name:
        meta.setdefault("metadata", {})
        if isinstance(meta["metadata"], dict):
            meta["metadata"]["andromeda-display-name"] = str(meta["name"])
        meta["name"] = md.parent.name
    d = " ".join(str(meta.get("description") or "").split())
    if len(d) > 1024:
        meta["description"] = d[:1023].rstrip() + "…"
    return "---\n" + _yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---" + parts[2]


_FORMATS = {
    "documento-word": r"docx?|word|documentos?|informes?|cartas?|actas?|propuestas?|memorias?|contratos?|dossier|reports?|letters?|minutes",
    "presentacion": r"pptx?|powerpoint|presentaci[oó]n(?:es)?|diapositivas?|charlas?|exposici[oó]n|slides?|presentations?|deck",
    "hoja-de-calculo": r"hojas?|excel|xlsx?|csv|spreadsheet|tablas?|plantillas?|libro|presupuestos?|gastos?|inventario|c[aá]lculo",
}


def format_matches(sk, prompt):
    """Only automatic selection of built-in formats. Explicit /commands take precedence."""
    pat = _FORMATS.get(getattr(sk, "id", ""))
    if not pat or getattr(sk,"user_created",False) or not prompt or prompt.lstrip().startswith("/"):
        return True
    return bool(re.search(r"\b(?:"+pat+r")\b",prompt,re.I))


def _non_trigger_hit(sk, term_set: set) -> str | None:
    """HF 1.2: frase de `non_triggers` cuyas raíces con contenido están TODAS en el mensaje. Solo afecta a la activación sola."""
    from app.rag.bm25 import _normalize
    for frase in getattr(sk, "non_triggers", None) or ():
        raices = _stems(w for w in _normalize(frase) if w not in _STOPWORDS)
        if len(raices) >= 2 and raices <= term_set:
            return frase
    return None


def _auto_off(sk: "Skill") -> bool:
    """No se activa sola: creada desde una conversación («andromeda-auto: false») o, NEW-62, solo invocable por el usuario
    (con efectos laterales o declarada así). Esas solo entran con «/nombre»."""
    if str(sk.metadata.get("andromeda-auto", "")).lower() == "false":
        return True
    from app.skills.policy import model_may_invoke
    return not model_may_invoke(sk)


def _verified(sk: "Skill") -> bool:
    from app.skills.verified import is_verified
    return is_verified(sk.id, Path(sk.path).parent)


def _policy(sk: "Skill") -> dict:
    from app.skills.policy import describe
    return describe(sk)


def _load_skill(md: Path, *, lenient: bool = False) -> tuple[Skill | None, list]:
    """Lee una SKILL.md con el parser del estándar. Devuelve (skill|None, errores). `lenient` (skills de plugins): si falla
    solo por nombre/longitud de la descripción, se normaliza en memoria y se carga con un aviso."""
    r = spec.parse_skill_file(md)
    if not r.ok and lenient and (txt := _lenient_text(md)):
        r2 = spec.parse_text(txt, md.parent.name)
        if r2.ok:
            r2.warnings = [*r2.warnings, "normalizada al cargar (nombre o descripción fuera del estándar): " + "; ".join(map(str, r.errors))]
            r = r2
    if not r.ok:
        return None, r.errors
    d = r.skill
    files = spec.list_files(md.parent)
    _validos, _invalidos = parse_modes(d["metadata"].get("andromeda-modes"))
    if _invalidos:                                      # N41-007: error visible, no «ambos» en silencio
        r.warnings = [*r.warnings, f"andromeda-modes: valores desconocidos {_invalidos}; se usan solo {list(_validos) or 'ninguno'} "
                                   f"(válidos: {', '.join(MODES)})"]
    return Skill(id=d["id"], name=d["metadata"].get("andromeda-display-name") or d["name"], description=d["description"], specialists=d["specialists"],
                 triggers=d["triggers"], body=d["body"], path=str(md), license=d["license"],
                 compatibility=d["compatibility"], metadata=d["metadata"], allowed_tools=d["allowed_tools"],
                 warnings=r.warnings, files=files, has_scripts=any(spec.is_script(f) for f in files), non_triggers=d["non_triggers"],
                 required_tools=d["required_tools"], permissions=d["permissions"], scope=d["scope"]), []


def _load_command(md: Path) -> Skill | None:
    """Comando de un plugin de Claude (commands/<nombre>.md): frontmatter opcional (description, argument-hint,
    allowed-tools) + instrucciones. Se carga como skill con `andromeda-auto: false` (solo se activa con /nombre)."""
    import yaml as _yaml
    from app.platform_support.fastyaml import safe_load as _fast_safe_load
    try:
        raw = md.read_text(encoding="utf-8")
    except OSError:
        return None
    meta: dict = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            try:
                meta = _fast_safe_load(parts[1]) or {}
            except Exception:                                   # noqa: BLE001
                meta = {}
            body = parts[2]
    if not isinstance(meta, dict):
        meta = {}
    desc = str(meta.get("description") or next((x.strip("# ").strip() for x in body.splitlines() if x.strip()), md.stem))
    tools = meta.get("allowed-tools") or []
    if isinstance(tools, str):
        tools = [t.strip() for t in tools.split(",") if t.strip()]
    return Skill(id=md.stem, name=md.stem, description=desc[:1024], body=body.strip(), path=str(md),
                 metadata={"andromeda-auto": "false", "andromeda-kind": "command",
                           "argument-hint": str(meta.get("argument-hint") or "")},
                 allowed_tools=[str(t) for t in tools], files=[md.name])



# AME-015: al recortar un cuerpo que no cabe NUNCA se pierden en silencio las restricciones ni los criterios de salida (suelen ir al
# final). Los párrafos que prohíben o fijan la salida se conservan SIEMPRE; si ni ellos caben, la skill no se aplica y se dice.
_RESTRICCION = re.compile(
    r"(?i)\b(nunca|jam[aá]s|prohib\w*|no\s+(?:debes|debe|puedes|puede|uses|usar|hagas|hacer|incluyas|incluir|inventes|inventar|"
    r"reveles|reveles|ejecutes|escribas|env[ií]es|borres|toques|modifiques|menciones|respondas)|evita\w*|sin\s+(?:excepci[oó]n|"
    r"confirmaci[oó]n)|never|must\s+not|do\s+not|don't|forbidden|prohibit\w*|avoid|under\s+no\s+circumstances|"
    r"criterios?\s+de\s+(?:salida|aceptaci[oó]n|[eé]xito)|formato\s+de\s+salida|output\s+(?:format|criteria)|"
    r"restricciones?|constraints?|reglas\s+(?:estrictas|obligatorias))\b")


def _recortar_cuerpo(skill_id: str, body: str, tope: int, max_tokens: int) -> tuple[str, str]:
    partes = re.split(r"\n[ \t]*\n", body)
    crit = [i for i, p in enumerate(partes) if _RESTRICCION.search(p)]
    marca = "[… {n} párrafo(s) omitido(s) por presupuesto …]"
    coste_crit = sum(len(partes[i]) + 2 for i in crit) + len(marca.format(n=999)) + 2
    if coste_crit > tope:
        return (f"[La skill «{skill_id}» NO se ha aplicado: sus restricciones y criterios de salida no caben en su presupuesto "
                f"({max_tokens} tokens). No supongas que se ejecutan; pide a la persona que reduzca la skill.]",
                f"La skill «{skill_id}» supera su presupuesto ({max_tokens} tokens) y sus restricciones no caben: no se ha activado.")
    libre = tope - coste_crit
    mantener = set(crit)
    for i, p in enumerate(partes):                      # el resto se rellena desde el principio, sin saltos que descoloquen el orden
        if i in mantener:
            continue
        if len(p) + 2 > libre:
            break
        mantener.add(i)
        libre -= len(p) + 2
    out, omit, hueco = [], 0, 0
    for i, p in enumerate(partes):
        if i in mantener:
            if hueco:
                out.append(marca.format(n=hueco))
                hueco = 0
            out.append(p)
        else:
            hueco += 1
            omit += 1
    if hueco:
        out.append(marca.format(n=hueco))
    return "\n\n".join(out), (f"El cuerpo de la skill «{skill_id}» supera su presupuesto ({max_tokens} tokens) y se ha recortado "
                              f"({omit} párrafo(s) omitido(s); las restricciones y criterios de salida se conservan); "
                              "mueve detalle a references/.")


class SkillRegistry:
    """Descubre skills en disco e indexa sus descripciones para matching automático."""

    def __init__(self, skills_dir: str | Path, user_skills_dir: str | Path | None = None, extra_dirs: list[tuple] | None = None, defer: bool = False):
        self.skills_dir = Path(skills_dir)
        # Las skills del usuario viven aparte (en el directorio de datos) para
        # que actualizar la app no las pise nunca.
        self.user_skills_dir = Path(user_skills_dir) if user_skills_dir else None
        # (carpeta de skills, id del plugin[, modos]) de los plugins activos. PERF-ARCH: pasarlas al construir evita escanear
        # y parsear todos los SKILL.md dos veces en el arranque (antes: __init__ y luego set_extra_dirs).
        self.extra_dirs: list[tuple] = [(Path(e[0]), str(e[1]), tuple(e[2]) if len(e) > 2 else ()) for e in (extra_dirs or [])]
        self._lock = threading.Lock()                     # serializa recargas; los lectores no lo necesitan
        # NEW-112: ids evaluados como CANDIDATOS por el gate (eval/skills_gate.py): se ignora su «pendiente» SOLO en ese registro de
        # evaluación, para medir si se activaría. La app nunca lo rellena.
        self.candidates: set[str] = set()
        self.disabled_ids: frozenset = frozenset()        # AD4 IN: skills desactivadas para el proyecto (install_manifest.disabled_for)
        self.disabled_paths: frozenset = frozenset()
        self._state = _State()
        if not defer:                                     # R6: `defer=True` deja el registro vacío; el llamante hace reload()/set_extra_dirs()
            self.reload()

    # ── estado publicado (N41-008): propiedades de compatibilidad sobre UNA referencia ──────────────────
    @property
    def skills(self) -> dict:
        return self._state.skills

    @skills.setter
    def skills(self, v: dict) -> None:
        o = self._state
        self._state = _State(v, o.errors, o.index, o.qualified, o.short_plugins)

    @property
    def load_errors(self) -> list:
        return self._state.errors

    @load_errors.setter
    def load_errors(self, v: list) -> None:
        o = self._state
        self._state = _State(o.skills, v, o.index, o.qualified, o.short_plugins)

    @property
    def _index(self):
        return self._state.index

    @_index.setter
    def _index(self, v) -> None:
        o = self._state
        self._state = _State(o.skills, o.errors, v, o.qualified, o.short_plugins)

    def set_disabled(self, disabled: dict | None) -> int:
        """`install_manifest.disabled_for(proyecto)`: las skills de instalaciones desactivadas para ese proyecto no se cargan."""
        d = disabled or {}
        self.disabled_ids = frozenset((d.get("ids") or {}).get("skill", ()))
        self.disabled_paths = frozenset(d.get("paths") or ())
        return self.reload()

    def reload(self) -> int:
        """Reescanea el directorio de skills. Devuelve nº de skills cargadas.
        N41-008: se construye TODO (skills, errores, índice, mapas) aparte y se publica con una sola asignación; si la
        construcción falla, el catálogo activo no se toca y la excepción sube."""
        with self._lock:
            nuevo = self._build()
            self._state = nuevo
            return len(nuevo.skills)

    def _build(self) -> _State:
        skills: dict[str, Skill] = {}
        errores: list[dict] = []
        qualified: dict[str, list[str]] = {}
        short_plugins: dict[str, list[str]] = {}
        # Orden: primero las de fábrica, luego las del usuario (que tienen
        # prioridad si comparten id).
        # NEW-110: categorías de fábrica (config/skills/llm/<skill>/SKILL.md) se cargan como las de fábrica de primer nivel.
        cats = [(self.skills_dir / c, False, "", ()) for c in CATEGORIES if (self.skills_dir / c).is_dir()]
        fuentes = [(self.skills_dir, False, "", ()), *cats, *[(e[0], False, e[1], tuple(e[2]) if len(e) > 2 else ()) for e in self.extra_dirs],
                   (self.user_skills_dir, True, "", ())]
        origenes = _read_origins(self.user_skills_dir)      # NEW-41/60: skills de usuario que vinieron de un .zip ajeno
        for base, is_user, plugin, pmodes in fuentes:
            if not base or not base.exists():
                continue
            if plugin and base.name == "commands":           # comandos de un plugin de Claude: /nombre, nunca solos
                for md in sorted(base.glob("*.md")):
                    skill = _load_command(md)
                    if skill:
                        skill.plugin, skill.plugin_modes = plugin, pmodes
                        corto = skill.id
                        if skill.id in skills:
                            skill.id = f"{plugin}:{skill.id}"
                        skills[skill.id] = skill
                        qualified.setdefault(f"{plugin}:{corto}", []).append(skill.id)
                        short_plugins.setdefault(corto, []).append(skill.id)
                continue
            for sub in sorted(base.iterdir()):
                md = sub / "SKILL.md"
                if sub.is_dir() and not sub.name.startswith(".") and md.exists():
                    skill, errs = _load_skill(md, lenient=bool(plugin))
                    if skill and (skill.id in self.disabled_ids or (self.disabled_paths and os.path.normcase(str(md)) in self.disabled_paths)):
                        continue
                    if skill:
                        skill.user_created = is_user
                        o = origenes.get(sub.name) if is_user else None
                        if o and "andromeda-origin" not in skill.metadata:   # importada: no hereda la red global
                            skill.metadata = {**skill.metadata, "andromeda-origin": str(o.get("origin") or "imported")}
                        if is_user or plugin:                # NEW-111: el estado de revisión lo fija Andromeda, no la skill
                            skill.metadata = {k: v for k, v in skill.metadata.items() if k != "andromeda-review"}
                        if o and review_state(o, md) != "accepted" and sub.name not in self.candidates:
                            skill.metadata = {**skill.metadata, "andromeda-review": "pending"}
                        if (base.parent == self.skills_dir and base.name in CATEGORIES) or (plugin and (base / GATES_FILE).is_file()):
                            # NEW-112: skill de fábrica nueva (categoría): solo se activa sola con un gate REAL aprobado para ESTE SKILL.md.
                            # 01-dic: igual en los plugins de fábrica que traen `skills/gate.json` (sysadmin-ciberseguridad, mlops-datos y
                            # los plugins de empresa): activar el plugin no basta; sin gate aprobado, solo con «/nombre».
                            skill.metadata = {k: v for k, v in skill.metadata.items() if k != "andromeda-review"}
                            if review_state({"review": "accepted", "gate": read_gates(base).get(sub.name) or {}}, md) != "accepted" \
                                    and sub.name not in self.candidates:
                                skill.metadata = {**skill.metadata, "andromeda-review": "pending"}
                        skill.plugin = plugin
                        skill.plugin_modes = pmodes
                        corto = skill.id
                        # Dos plugins con la misma skill (p. ej. «call-prep» en sales y en small-business): la segunda
                        # se llama «plugin:skill», como en Claude. Las del usuario sí sustituyen a las de fábrica.
                        if plugin and skill.id in skills:
                            skill.id = f"{plugin}:{skill.id}"
                        skills[skill.id] = skill
                        if plugin:
                            qualified.setdefault(f"{plugin}:{corto}", []).append(skill.id)
                            short_plugins.setdefault(corto, []).append(skill.id)
                    else:                                   # una skill inválida no tumba a las demás
                        errores.append({"folder": sub.name, "user": is_user, "path": str(md),
                                        "message": "; ".join(str(e) for e in errs)})
        # Índice BM25 solo sobre las descripciones (en memoria, no persistido:
        # las skills viven en disco y se recargan al arrancar / bajo demanda).
        idx = BM25Index(self.skills_dir / ".skills_index.json", persist=False, prune=False)   # F17: nunca en el árbol versionado
        idx.chunks, idx.df = [], idx.df.__class__()
        for sid, sk in skills.items():
            if _auto_off(sk):
                continue            # NEW-62 / creada desde una conversación: nunca se activa sola (solo con /nombre, use_skill o «Activar en esta sesión»)
            # Se indexa nombre + descripción + cuerpo: la descripción sola es
            # demasiado corta para que BM25 discrimine bien entre 9+ skills.
            # La descripción pesa el triple por ser la señal más intencional.
            # 'triggers' son los términos que la gente usa de verdad al pedir esto;
            # pesan alto porque son la señal de intención más directa.
            doc = (f"{sk.name} {sk.description} {sk.description} "
                   f"{sk.triggers} {sk.triggers} {sk.triggers} {sk.body}")
            idx.add_document(sid, doc, meta={"name": sk.name})
        return _State(skills, errores, idx, qualified, short_plugins)

    def set_extra_dirs(self, dirs: list[tuple]) -> int:
        """Carpetas de skills de los plugins activos: (carpeta, id[, modos]). Recarga el registro."""
        self.extra_dirs = [(Path(e[0]), str(e[1]), tuple(e[2]) if len(e) > 2 else ()) for e in dirs]
        return self.reload()

    def match(self, prompt: str, k: int = 1, mode: str | None = None) -> list[Skill]:
        mode = mode or CURRENT_MODE.get()
        return self._match(prompt, k=k, mode=mode)[:k]       # N41-007: el modo filtra ANTES de decidir ganador/ambigüedad

    def _match(self, prompt: str, k: int = 1, mode: str | None = None) -> list[Skill]:
        """Skills cuya descripción encaja claramente con el prompt (ver `_rank`). Ante la duda, ninguna."""
        scored, _why = self._rank(prompt, mode, k)
        scored = [x for x in scored if x[0] >= _MIN_TERM_OVERLAP]
        if not scored:
            return []
        # Si la primera y la segunda empatan en solapamiento y score similar, la señal no es concluyente.
        if _ambiguous(scored):
            return []
        return [sk for _, _, sk in scored[:k]]

    def diagnose(self, prompt: str, mode: str | None = None, k: int = 5) -> dict:
        """15-dic: POR QUÉ se activa (o no) cada skill candidata, sin activar nada. Solo ids, cifras y raíces del propio texto.
        {"why_none": código | "", "candidates": [{id, overlap, score, status}]}; status: selected | ambiguous | weak.
        Códigos: few_terms (mensaje sin sustancia), no_hits (nada del índice comparte palabras), weak (solo una coincidencia),
        ambiguous (dos skills empatan)."""
        mode = mode or CURRENT_MODE.get()
        scored, why = self._rank(prompt, mode, k)
        fuertes = [x for x in scored if x[0] >= _MIN_TERM_OVERLAP]
        amb = len(fuertes) > 1 and _ambiguous(fuertes)
        out = []
        for i, (ov, sc, sk) in enumerate(scored[:k]):
            st = "weak" if ov < _MIN_TERM_OVERLAP else ("ambiguous" if amb and ov == fuertes[0][0] else ("selected" if i == 0 else "weak"))
            out.append({"id": sk.id, "overlap": ov, "score": round(float(sc), 3), "status": st})
        if not why:
            why = "ambiguous" if amb else ("" if fuertes else ("weak" if scored else "no_hits"))
        return {"why_none": why, "candidates": out}

    def _rank(self, prompt: str, mode: str | None = None, k: int = 1) -> tuple[list, str]:
        """Candidatas ordenadas [(solapamiento, score BM25, skill)] con solapamiento ≥ 1, y un código si no puede haber ninguna.

        No basta el score BM25 crudo: su escala depende del tamaño del índice
        (con pocas skills el IDF se desploma y nada supera un umbral fijo). El
        criterio decisivo es cuántos términos con contenido del prompt aparecen
        de verdad en la skill; BM25 solo decide el orden entre las candidatas.

        Ante la duda no se activa nada: inyectar la instrucción equivocada es
        peor que no inyectar ninguna.
        """
        st = self._state                                   # una sola referencia: catálogo coherente aunque haya un reload
        if not st.skills or st.index is None:
            return [], "no_hits"
        from app.rag.bm25 import _normalize
        terms = [w for w in _normalize(prompt) if w not in _STOPWORDS]
        owners = self._trigger_owners(mode, st)
        comunes = self._common_stems(mode, st)
        # Palabras de activación exclusivas de una skill que aparecen en el prompt. Solo las largas y específicas
        # («flashcards», «traceback», «refactoriza»): una corta y común («ideas», «correo») no basta por sí sola.
        fuertes = {_stem(w) for w in terms if len(w) >= 8 and len(owners.get(_stem(w), ())) == 1}
        # Un prompt con poca sustancia (saludos, "gracias") nunca necesita skill. Con 2 términos solo si uno es
        # una palabra de activación exclusiva («summarize this document»).
        if len(terms) < _MIN_CONTENT_TERMS and not (len(terms) >= 2 and fuertes):
            return [], "few_terms"

        # El índice devuelve fragmentos: una skill larga aparece varias veces. Se deja el mejor de cada skill; si no,
        # la misma skill «empataba consigo misma» y se descartaba por ambigua.
        # Con modo, se piden todos los fragmentos con señal y se descartan los de skills de otro modo ANTES de recortar:
        # si no, las de otro modo llenarían el top y dejarían fuera a la válida.
        crudos = st.index.query(" ".join(terms), k=len(st.index.chunks) if mode or any(s.scope != "global" for s in st.skills.values()) else max(k, 2) * 4)
        mejores: dict[str, dict] = {}
        for h in crudos:
            sk0 = st.skills.get(h["doc_id"])
            if sk0 is None or not _eligible(sk0, mode):
                continue
            if h["doc_id"] not in mejores or h["score"] > mejores[h["doc_id"]]["score"]:
                mejores[h["doc_id"]] = h
        hits = sorted(mejores.values(), key=lambda h: -h["score"])
        if not hits:
            return [], "no_hits"

        # Solapamiento real de términos con cada candidata.
        term_set = _stems(terms)
        scored = []
        for h in hits:
            sk = st.skills.get(h["doc_id"])
            if not sk:
                continue
            if not format_matches(sk,prompt):
                continue
            if _non_trigger_hit(sk, term_set):
                continue
            doc_terms, trigger_terms = _skill_terms(st, sk)
            # Las raíces que comparten muchas skills («escribe», «código») no distinguen a ninguna: no cuentan.
            overlap = len({w for w in term_set & doc_terms if w not in comunes})
            # Palabra de activación EXCLUSIVA de esta skill («flashcards», «traceback»): vale doble. Una sola basta
            # para activarla, pero solo si ninguna otra skill la comparte (si no, sería una coincidencia ambigua).
            overlap += sum(1 for w in fuertes & trigger_terms if owners.get(w) == {sk.id})
            # «revisa este código»: una raíz exclusiva de la skill + una genérica que también aparece en ella
            # («código») es señal suficiente, aunque la exclusiva sea corta.
            if overlap == 1 and (term_set & doc_terms & comunes):
                if any(owners.get(w) == {sk.id} for w in term_set & doc_terms - comunes):
                    overlap += 1
            if overlap >= 1:
                scored.append((overlap, h["score"], sk))
        # Orden: primero por solapamiento, luego por score BM25.
        scored.sort(key=lambda x: (-x[0], -x[1]))
        return scored, ""

    def _trigger_owners(self, mode: str | None = None, st: "_State | None" = None) -> dict[str, set[str]]:
        """Raíz de cada palabra de activación → ids de las skills (elegibles en `mode`) que la declaran."""
        st = st or self._state
        clave = (mode, CURRENT_SCOPE.get())
        if clave in st.owners:
            return st.owners[clave]
        out: dict[str, set[str]] = {}
        for sk in st.skills.values():
            if _auto_off(sk) or not _eligible(sk, mode):
                continue                        # no se activa sola / otro modo: no puede quitar exclusividad a las que sí
            for w in _skill_terms(st, sk)[1]:
                out.setdefault(w, set()).add(sk.id)
        st.owners[clave] = out
        return out

    def _common_stems(self, mode: str | None = None, st: "_State | None" = None) -> frozenset[str]:
        """Raíces presentes en el texto de 3 o más skills: demasiado genéricas para decidir cuál activar."""
        st = st or self._state
        clave = (mode, CURRENT_SCOPE.get())
        if clave in st.commons:
            return st.commons[clave]
        cuenta: dict[str, int] = {}
        elegibles = 0
        for sk in st.skills.values():
            if _auto_off(sk) or not _eligible(sk, mode):
                continue
            elegibles += 1
            for w in _skill_terms(st, sk)[0]:
                cuenta[w] = cuenta.get(w, 0) + 1
        # «Común» = aparece en muchas skills. Con un umbral fijo (4), al crecer el catálogo con plugins palabras con señal como
        # «revisa» pasaban a comunes y la skill de revisión de código dejaba de activarse: el umbral escala con el catálogo.
        # 30-nov: el umbral se calcula sobre las MISMAS skills que se cuentan (las que pueden activarse solas en este modo). Con el total,
        # las pendientes de gate (llm/, adaptadas/) inflaban el umbral y palabras genéricas («escribe») dejaban de ser comunes.
        umbral = max(4, -(-elegibles * 15 // 100))
        st.commons[clave] = frozenset(w for w, n in cuenta.items() if n >= umbral)
        return st.commons[clave]

    def list_skills(self) -> list[dict]:
        return [{"id": s.id, "name": s.name, "description": s.description,
                 "specialists": s.specialists, "triggers": s.triggers,
                 "user_created": s.user_created, "allowed_tools": s.allowed_tools,
                 "has_scripts": s.has_scripts, "warnings": s.warnings, "license": s.license,
                 "modes": list(skill_modes(s)), "plugin": s.plugin,
                 "required_tools": s.required_tools, "permissions": s.permissions, "scope": s.scope, "verified": _verified(s),
                 "kind": s.metadata.get("andromeda-kind", "skill"), **_policy(s)}
                for s in list(self._state.skills.values())]

    def get(self, skill_id: str) -> Skill | None:
        return self.skills.get(skill_id)

    # ── Presupuesto de contexto (capa ⑤) y activación ───────────────────────

    def metadata_block(self, prompt: str = "", *, max_skills: int = 8, tokens_per_skill: int = 100,
                       max_tokens: int | None = None) -> tuple[str, int]:
        """Texto de la capa ⑤: «- nombre: descripción» con tope por skill y de nº de skills.
        NEW-115: `max_tokens` = presupuesto de las líneas del índice (≈ caracteres/4; la cabecera es fija y no cuenta): las que no
        caben se omiten (siguen alcanzables por BM25 o /nombre). La curación (`skills/curation.py`) lo mantiene bajo el presupuesto.

        Entran primero las que mejor encajan con el prompt (BM25) y, si sobra sitio, el resto en orden estable.
        Devuelve (texto, nº de skills omitidas); las omitidas siguen siendo alcanzables por BM25 o por /nombre.
        """
        skills = self.skills                                    # una referencia: coherente aunque haya un reload
        if not skills:
            return "", 0
        mode = CURRENT_MODE.get()
        from app.skills.policy import model_may_invoke
        visibles = {i for i, s in skills.items() if model_may_invoke(s) and in_scope(s)}      # NEW-62: el modelo no ve lo que no puede lanzar
        ids = [s.id for s in self.match(prompt, k=max_skills) if s.id in visibles] if prompt else []
        ids += [i for i in sorted(visibles) if i not in ids and (not mode or mode in skill_modes(skills[i]))]
        ids = ids[:max_skills]
        tope = tokens_per_skill * 4
        lineas = []
        for i in ids:
            sk = skills[i]
            linea = f"- {sk.id}: {sk.description}"
            if len(linea) > tope:
                linea = linea[:tope - 1].rstrip() + "…"
            lineas.append(linea)
        if max_tokens is not None:
            import math
            while lineas and sum(math.ceil(len(x) / 4) for x in lineas) > max_tokens:
                lineas.pop()
        omitidas = len(visibles) - len(lineas)
        texto = "Skills disponibles (actívalas con /nombre o se activan solas si encajan):\n" + "\n".join(lineas)
        return texto, omitidas

    def resolve_detail(self, prompt: str) -> dict:
        """«/nombre» y «/plugin:skill» (N41-006). {"skill", "rest", "ambiguous"}: un nombre corto que comparten varios plugins
        NO elige uno en silencio: `ambiguous` lista los nombres cualificados. Solo se mira el catálogo cargado (nunca
        se construye una ruta a partir del texto)."""
        m = _SLASH.match(prompt or "")
        if not m:
            return {"skill": None, "rest": prompt, "ambiguous": []}
        st = self._state
        token, rest = m.group(1), (m.group(2) or "").strip()
        if ":" in token:
            plug = token.split(":", 1)[0]
            cands = [i for i in dict.fromkeys(st.qualified.get(token, ())) if (c := st.skills.get(i)) is not None and c.plugin == plug]
            if not cands and (c := st.skills.get(token)) is not None and c.plugin == plug:
                cands = [token]
        else:
            c = st.skills.get(token)
            cands = [token] if c is not None else []
            if c is not None and c.plugin:                  # la de fábrica/usuario manda; entre plugins no se elige solo
                rivales = [i for i in dict.fromkeys(st.short_plugins.get(token, ())) if (r := st.skills.get(i)) is not None and r.plugin]
                if len(rivales) > 1:
                    return {"skill": None, "rest": prompt, "ambiguous": sorted(f"{st.skills[i].plugin}:{token}" for i in rivales)}
        if len(cands) > 1:
            return {"skill": None, "rest": prompt, "ambiguous": sorted(f"{st.skills[i].plugin}:{token.split(':', 1)[1]}" for i in cands)}
        if not cands:
            return {"skill": None, "rest": prompt, "ambiguous": []}
        from app.skills.policy import user_may_invoke
        if not user_may_invoke(st.skills[cands[0]]):           # NEW-62: «user-invocable: false» → no se lanza con /nombre
            return {"skill": None, "rest": prompt, "ambiguous": [], "not_user_invocable": cands[0]}
        return {"skill": st.skills[cands[0]], "rest": rest, "ambiguous": []}

    def resolve(self, prompt: str) -> tuple[Skill | None, str]:
        """Activación explícita por «/nombre» o «/plugin:skill». Devuelve (skill, resto del mensaje) o (None, prompt)."""
        d = self.resolve_detail(prompt)
        return d["skill"], d["rest"]

    def body_for(self, skill: Skill, max_tokens: int = 5000, *, model: str | None = None,
                 power: str | None = None) -> tuple[str, str]:
        """Cuerpo de la skill dentro de su presupuesto. Devuelve (texto, aviso); aviso vacío si cabe entera.
        15-dic: profundidad por modelo y potencia (skills/depth.py): «## Versión compacta» con modelos pequeños o potencia
        Rápido, «## Ampliación» con modelos grandes o potencia Máximo. Sin esas secciones, el cuerpo de siempre.
        NEW-110: si la skill declara `andromeda-model-profile: "true"`, se añade el perfil MEDIDO del modelo activo (o «no medido»)."""
        from app.skills import depth
        body = depth.select_body(skill.body, depth.level_for(model, power))
        if "references/criterio.md" in (getattr(skill, "files", None) or ()) and "assets/casos.json" in skill.files:
            body = (f"Para comprobar la entrega usa skill_resource con name={skill.id} y file=references/criterio.md. "
                    "Si necesitas ejemplos de activación consulta assets/casos.json.\n" + body)
        if model and str(skill.metadata.get("andromeda-model-profile", "")).lower() == "true":
            from app.skills import llm_profiles
            body = body + "\n\n" + llm_profiles.render(llm_profiles.profile_for(model, base=self.skills_dir))
        tope = max_tokens * 4
        if len(body) <= tope:
            return body, ""
        return _recortar_cuerpo(skill.id, body, tope, max_tokens)

    # ── Historial de versiones de las skills del usuario ───────────────────
    # Se guarda SOLO SKILL.md (no los archivos de apoyo), fuera de la carpeta de skills para que no se cargue como skill.
    MAX_VERSIONS = 20
    _VER_RE = re.compile(r"\d{8}T\d{6}-\d{6}")

    def _history_dir(self, skill_id: str) -> Path | None:
        if self.user_skills_dir is None or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", skill_id or ""):
            return None
        return self.user_skills_dir.parent / "skill_history" / skill_id

    def _snapshot(self, skill_id: str) -> str | None:
        """Guarda la versión actual de SKILL.md antes de cambiarla o borrarla. None si no hay nada nuevo que guardar."""
        h = self._history_dir(skill_id)
        actual = (self.user_skills_dir / skill_id / "SKILL.md") if h else None
        if h is None or not actual.is_file():
            return None
        texto = actual.read_text(encoding="utf-8")
        previas = sorted(h.glob("*.md")) if h.is_dir() else []
        if previas and previas[-1].read_text(encoding="utf-8") == texto:
            return None                                          # idéntica a la última guardada
        from datetime import datetime
        ver = datetime.now().strftime("%Y%m%dT%H%M%S-%f")
        h.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt
        _awt(h / f"{ver}.md", texto)
        for vieja in sorted(h.glob("*.md"))[:-self.MAX_VERSIONS]:
            vieja.unlink(missing_ok=True)
        return ver

    def history(self, skill_id: str) -> list[dict]:
        """Versiones guardadas, de la más reciente a la más antigua."""
        h = self._history_dir(skill_id)
        if h is None or not h.is_dir():
            return []
        out = []
        for f in sorted(h.glob("*.md"), reverse=True):
            if self._VER_RE.fullmatch(f.stem):
                t = f.read_text(encoding="utf-8")
                out.append({"version": f.stem, "chars": len(t), "preview": " ".join(t.split("---", 2)[-1].split())[:160]})
        return out

    def restore_version(self, skill_id: str, version: str) -> Skill:
        """Vuelve a una versión anterior. La actual se guarda antes, así que restaurar también se puede deshacer."""
        h = self._history_dir(skill_id)
        if h is None or not self._VER_RE.fullmatch(version or ""):
            raise ValueError("versión no válida")
        origen = h / f"{version}.md"
        if not origen.is_file():
            raise ValueError("esa versión no existe")
        texto = origen.read_text(encoding="utf-8")
        r = spec.parse_text(texto, skill_id)                    # N41-008: se valida ANTES de tocar la skill activa o el historial
        if not r.ok:
            raise ValueError("esa versión ya no es válida: " + "; ".join(str(e) for e in r.errors))
        folder = self.user_skills_dir / skill_id
        self._snapshot(skill_id)
        folder.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt
        _awt(folder / "SKILL.md", texto)
        self.reload()
        if skill_id not in self.skills:
            raise ValueError(next((e["message"] for e in self.load_errors if e["folder"] == skill_id), "skill inválida"))
        return self.skills[skill_id]

    # ── Skills creadas por el usuario ───────────────────────────────────────

    def save_user_skill(self, skill_id: str, name: str, description: str,
                        body: str, triggers: str = "", extra_meta: dict | None = None) -> Skill:
        """Crea o actualiza una skill del usuario (formato estándar) y recarga el índice."""
        if self.user_skills_dir is None:
            raise RuntimeError("No hay directorio de skills de usuario configurado")
        safe_id = spec.slugify(skill_id)
        if not safe_id:
            raise ValueError("Identificador de skill inválido")
        if not description.strip():
            raise ValueError("La descripción es obligatoria: es lo que decide cuándo se activa")
        desc = " ".join(description.split())
        if len(desc) > spec.MAX_DESC:
            raise ValueError(f"La descripción admite como máximo {spec.MAX_DESC} caracteres")
        folder = self.user_skills_dir / safe_id
        fm: dict = {"name": safe_id, "description": desc}
        meta = {}
        if triggers.strip():
            meta["andromeda-triggers"] = triggers.strip()
        if name and name.strip() and name.strip() != safe_id:
            meta["andromeda-display-name"] = name.strip()
        for k, v in (extra_meta or {}).items():
            meta[str(k)] = str(v)
        if meta:
            fm["metadata"] = meta
        import yaml
        texto = "---\n" + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=1000) + "---\n" + (body or "").strip() + "\n"
        r = spec.parse_text(texto, safe_id)                      # N41-008: lo inválido no llega a disco ni crea versión
        if not r.ok:
            raise ValueError("; ".join(str(e) for e in r.errors) or "skill inválida")
        actual = folder / "SKILL.md"
        if not (actual.is_file() and actual.read_text(encoding="utf-8") == texto):      # guardar lo mismo no crea versión
            self._snapshot(safe_id)
        folder.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt
        _awt(actual, texto)
        self.reload()
        if safe_id not in self.skills:
            raise ValueError(next((e["message"] for e in self.load_errors if e["folder"] == safe_id), "skill inválida"))
        return self.skills[safe_id]

    def delete_user_skill(self, skill_id: str) -> bool:
        """Borra una skill del usuario. Las de fábrica no se pueden borrar."""
        if self.user_skills_dir is None or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", skill_id or ""):
            return False
        folder = self.user_skills_dir / skill_id
        if not folder.exists():
            return False
        self._snapshot(skill_id)                       # borrar tampoco es definitivo: queda la última versión
        import shutil
        shutil.rmtree(folder, ignore_errors=True)
        _write_origin(self.user_skills_dir, skill_id, None)
        self.reload()
        return True

    # ── Instalar y compartir (zip) ──────────────────────────────────────────

    def install_zip(self, data: bytes, *, replace: bool = False, origin: dict | None = None) -> Skill:
        """Instala una skill desde .zip a la carpeta del usuario. Los scripts no se activan.
        Sin `replace` nunca pisa una existente. Con `replace` (actualización ya revisada por la persona) guarda una copia
        del SKILL.md en el historial y aparta la carpeta anterior; si la nueva no carga, se restaura la anterior.
        `origin` (NEW-41/60) queda registrado aparte: una skill importada no hereda la red global aunque no declare nada."""
        if self.user_skills_dir is None:
            raise RuntimeError("No hay directorio de skills de usuario configurado")
        self.user_skills_dir.mkdir(parents=True, exist_ok=True)
        apartada = None
        nombre = spec.inspect_zip(data).get("name") or ""
        if replace and nombre and re.fullmatch(r"[a-z0-9][a-z0-9-]*", nombre) and (self.user_skills_dir / nombre).is_dir():
            self._snapshot(nombre)
            import time as _t
            apartada = self.user_skills_dir / f".replaced-{nombre}-{int(_t.time() * 1000)}"
            (self.user_skills_dir / nombre).rename(apartada)
        try:
            dest = spec.extract_zip(data, self.user_skills_dir)
        except Exception:
            if apartada is not None:
                apartada.rename(self.user_skills_dir / nombre)
            raise
        if origin is not None:
            _write_origin(self.user_skills_dir, dest.name, origin)
        self.reload()
        if dest.name not in self.skills:
            if apartada is not None:
                import shutil
                shutil.rmtree(dest, ignore_errors=True)
                apartada.rename(dest)
                self.reload()
            raise ValueError("la skill instalada no se pudo cargar")
        if apartada is not None:
            import shutil
            shutil.rmtree(apartada, ignore_errors=True)
        return self.skills[dest.name]

    def origin_of(self, skill_id: str) -> dict | None:
        return _read_origins(self.user_skills_dir).get(skill_id)

    def export_zip(self, skill_id: str) -> bytes:
        """NEW-40: .zip portable con `andromeda-plugin.json` (formato de paquetes + huellas, política, requisitos y nombres de secretos).
        Si la skill trae un manifiesto firmado que sigue cuadrando con sus archivos, se conserva tal cual (la firma viaja).
        Lanza ValueError si algún archivo contiene lo que parece una credencial: un paquete no lleva secretos."""
        from app.skills import integrity
        sk = self.skills.get(skill_id)
        if sk is None:
            raise KeyError(skill_id)
        folder = Path(sk.path).parent
        hashes = integrity.folder_hashes(folder)
        textos = {}
        for rel in hashes:
            try:
                textos[rel] = (folder / rel).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue                                         # binarios: no son texto donde pegar una clave
        hallazgos = integrity.secret_findings(textos)
        if hallazgos:
            raise ValueError("no se exporta: parece haber credenciales en " + ", ".join(sorted({h["file"] for h in hallazgos})))
        previo, _ = integrity.read_manifest_from_folder(folder)
        if previo and integrity.verify(previo, hashes, None)["status"] in ("integrity_only", "untrusted"):
            manifest = previo                                    # sin tocar: archivos intactos (firmado o no)
        else:
            manifest = integrity.build_skill_manifest(sk, hashes)
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rel in sorted(hashes):
                z.write(folder / rel, f"{folder.name}/{rel}")
            z.writestr(f"{folder.name}/{integrity.MANIFEST_FILE}", json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True))
        return buf.getvalue()


# ── NEW-111/112: revisión de una skill importada. Activa sola solo si una persona la revisó Y pasó el gate de evals con ESTE SKILL.md.
CATEGORIES = ("llm", "adaptadas")          # adaptadas: skills de terceros (licencia permisiva) reescritas; mismo gate que llm/


def file_sha(md: Path) -> str:
    import hashlib
    try:
        return hashlib.sha256(Path(md).read_bytes()).hexdigest()
    except OSError:
        return ""


def review_state(origin: dict, md: Path) -> str:
    """accepted | pending. Migración: un registro anterior a NEW-111 (sin clave «review») se respeta tal cual (accepted)."""
    if "review" not in origin:
        return "accepted"
    if origin.get("review") != "accepted":
        return "pending"
    g = origin.get("gate") or {}
    return "accepted" if g.get("passed") is True and g.get("sha256") == file_sha(md) else "pending"


GATES_FILE = "gate.json"


def read_gates(cat_dir) -> dict:
    try:
        d = json.loads((Path(cat_dir) / GATES_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_gate(cat_dir, skill_id: str, gate: dict) -> None:
    d = read_gates(cat_dir)
    d[skill_id] = gate
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(Path(cat_dir) / GATES_FILE, d, ensure_ascii=False, indent=1, sort_keys=True)


def set_review(base, skill_id: str, *, review: str | None = None, gate: dict | None = None) -> dict | None:
    """Actualiza la revisión («accepted»/«rejected») o el resultado del gate de una skill de usuario con origen registrado."""
    d = _read_origins(base)
    if skill_id not in d:
        return None
    o = dict(d[skill_id])
    if review is not None:
        o["review"] = review
    if gate is not None:
        o["gate"] = gate
    _write_origin(base, skill_id, o)
    return o


# ── NEW-41/60: de dónde vino cada skill de usuario (fuera de la carpeta de la skill, para no alterar sus huellas) ──
_ORIGINS = ".origins.json"


def _read_origins(base) -> dict:
    if not base:
        return {}
    try:
        d = json.loads((Path(base) / _ORIGINS).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_origin(base, skill_id: str, info: dict | None) -> None:
    d = _read_origins(base)
    if info is None:
        if skill_id not in d:
            return
        d.pop(skill_id, None)
    else:
        d[skill_id] = info
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(Path(base) / _ORIGINS, d, ensure_ascii=False, indent=1, sort_keys=True)
