"""
linear_orchestrator.py — Orquestador lineal de Andromeda Lite.

A diferencia de la orquestación multi-IA de Pro (varios especialistas en paralelo
+ fusión), Lite usa UN solo modelo y ajusta su POTENCIA de forma lineal según la
complejidad de cada petición:

    prompt simple   → nivel bajo  (modelo pequeño, rápido, menos VRAM)
    prompt complejo → nivel alto  (modelo grande, más capaz)

La complejidad se estima con señales del propio prompt (longitud, tipo de tarea,
palabras que indican razonamiento, código o análisis profundo) y se acota por el
hardware disponible: nunca se elige un nivel que el equipo no pueda mover.

El usuario puede forzar un nivel manualmente (low/mid/high/ultra) o dejar 'auto',
en cuyo caso decide este orquestador. Es determinista y explicable: devuelve la
razón de la decisión para mostrarla en la UI.
"""
from __future__ import annotations

from dataclasses import dataclass

LEVELS = ["low", "mid", "high", "ultra"]

# Señales léxicas que empujan la complejidad hacia arriba.
_HEAVY_HINTS = (
    "demuestra", "demostrar", "analiza a fondo", "análisis detallado", "optimiza",
    "refactoriza", "arquitectura", "diseña un sistema", "explica en detalle",
    "compara exhaustivamente", "razona paso a paso", "prueba matemática",
    "algoritmo", "complejidad computacional", "concurrencia", "multihilo",
    "prove", "derive", "step by step", "in depth", "comprehensive", "design a system",
    "debuggea", "debuggear", "depura", "stack trace", "segmentation fault", "traceback",
)
_CODE_HINTS = (
    "```", "def ", "class ", "function", "import ", "SELECT ", "async ",
    "regex", "compile",
)
_LIGHT_HINTS = (
    "hola", "gracias", "resume en una línea", "sí o no", "traduce", "qué hora",
    "define brevemente", "lista rápida", "hello", "thanks", "tldr",
)


@dataclass
class PowerDecision:
    level: str            # low | mid | high | ultra
    score: float          # 0..1 complejidad estimada
    reason: str           # explicación legible
    forced: bool          # True si lo fijó el usuario
    no_viable: object | None = None   # AME-011: NoViable tipado (level == "") si ningún nivel cumple los requisitos duros
    shadow: dict | None = None        # AME-010: registro del modo sombra (v2 junto a v1)


def _complexity_score(prompt: str) -> float:
    """Estima la complejidad del prompt en [0, 1] a partir de señales objetivas.

    Filosofía: la NATURALEZA de la tarea manda sobre la longitud. Pedir
    "refactoriza esta función" es trabajo de alto nivel aunque sea corto, así que
    una sola señal pesada ya empuja a 'high'; dos o más (o señal pesada + código)
    tienden a 'ultra'. La longitud y el nº de preguntas solo afinan al alza.
    """
    if not prompt:
        return 0.0
    p = prompt.lower()
    score = 0.0

    heavy = sum(1 for h in _HEAVY_HINTS if h in p)
    code = sum(1 for h in _CODE_HINTS if h.lower() in p)
    explica = any(v in p for v in ("explica", "explain", "cómo funciona", "how does",
                                   "por qué", "why", "describe", "diferencia entre",
                                   "resume", "summarize", "compara", "compare"))
    # Verbos de redacción/creación → tarea de nivel medio aunque sea corta
    crea = any(v in p for v in ("escribe", "redacta", "genera", "crea ", "write ",
                                "draft", "compose", "haz un", "hazme un", "dame un"))

    # 1. Señales de tarea pesada — la primera vale mucho (lleva a 'high'),
    #    las siguientes suman menos (rendimientos decrecientes hacia 'ultra').
    if heavy >= 1:
        score += 0.55                       # una sola señal pesada → ya 'high'
        score += min(heavy - 1, 2) * 0.10   # cada señal extra acerca a 'ultra'

    # 2. Señales de código (un bloque, def, traceback…) → trabajo técnico real
    if code >= 1:
        score += 0.34
        score += min(code - 1, 2) * 0.06

    # 3. Verbos explicativos/comparativos → complejidad media de base
    if explica:
        score += 0.30

    # 4. Verbos de redacción/creación → nivel medio de base
    if crea:
        score += 0.26

    # 5. Longitud: afina al alza, no domina (~500+ chars = petición sustancial)
    score += min(len(prompt) / 500.0, 1.0) * 0.20

    # 6. Varias preguntas/pasos en una misma petición
    questions = p.count("?") + p.count("¿")
    score += min(questions / 5.0, 1.0) * 0.10

    # 6b. 15-dic: problemas de VARIOS PASOS o VARIAS CONDICIONES (datos + restricciones + relaciones + secuencia). Antes un
    #     enunciado de 3 cajas con «el doble», «5 menos» y «si en total hay 45» puntuaba 0,11 → «low» (modelo pequeño, sin pensar).
    from app.providers.multistep import THRESHOLD as _MS_T, signals as _ms_signals
    multi = _ms_signals(prompt)
    if multi >= _MS_T + 2:
        score += 0.60                       # muchos factores → 'high' seguro, 'ultra' si además es largo o técnico
    elif multi >= _MS_T:
        score += 0.50                       # varios factores → 'high' (razona antes de responder)
    elif multi == _MS_T - 1:
        score += 0.25                       # dos factores → al menos 'mid'

    # 7. Señales de tarea trivial (saludos, traducir, una línea) → bajan fuerte,
    #    pero solo si no hay ninguna señal de tarea compleja.
    light = sum(1 for h in _LIGHT_HINTS if h in p)
    if light and heavy == 0 and code == 0 and multi < _MS_T and len(prompt) < 120:
        score -= 0.45

    return max(0.0, min(score, 1.0))


def _score_to_level(score: float) -> str:
    """Mapea la complejidad a un nivel de potencia (lineal por tramos)."""
    if score < 0.22:
        return "low"
    if score < 0.50:
        return "mid"
    if score < 0.66:
        return "high"
    return "ultra"


def estimate_level(prompt: str) -> str:
    """Nivel que pediría el encargo solo por su complejidad (sin hardware ni modelos). Lo usa la sugerencia de potencia."""
    return _score_to_level(_complexity_score(prompt or ""))


def _cap_by_hardware(level: str, max_level: str | None) -> str:
    """No permite subir por encima de lo que el hardware puede mover."""
    if not max_level or max_level not in LEVELS:
        return level
    return level if LEVELS.index(level) <= LEVELS.index(max_level) else max_level


def hardware_max_level(hardware, tiers=None) -> str:
    """Nivel más alto que mueve el equipo: el de su tier o uno superior si el modelo asignado a ese nivel cabe en memoria.

    El tier solo mira la VRAM total (T4 = 48 GB): un Mac de 48 GB quedaba en T3 y «Máximo» nunca se podía elegir, aunque su
    modelo ocupara 21 GiB."""
    top = LEVELS[max(1, min(4, int(getattr(hardware, "max_tier", 4) or 4))) - 1]
    budget = memory_budget_gb(float(getattr(hardware, "total_vram_gb", 0) or 0), float(getattr(hardware, "ram_total_gb", 0) or 0))
    for name in LEVELS[LEVELS.index(top) + 1:]:
        level = getattr(tiers, name, None) if tiers else None
        if level and level.model_name and 0 < level.vram_required_gb <= budget:
            top = name
    return top


def app_max_level(app) -> str | None:
    """`hardware_max_level` del equipo y los niveles de la app en marcha; None sin hardware detectado."""
    hw, reg = getattr(app.state, "hardware", None), getattr(app.state, "registry", None)
    return hardware_max_level(hw, reg.get_tiers("generalist") if reg else None) if hw else None


def usable_levels(hardware, tiers) -> set[str]:
    """Niveles que se pueden elegir: hasta el tope del equipo y con un modelo que cabe. Es lo mismo que aplica el chat."""
    budget = memory_budget_gb(hardware.total_vram_gb, hardware.ram_total_gb)
    top = LEVELS.index(hardware_max_level(hardware, tiers))
    return {n for n in LEVELS[:top + 1] if (lv := getattr(tiers, n)) and lv.vram_required_gb <= budget}


def decide_power(
    prompt: str,
    *,
    user_choice: str | None = None,
    hardware_max_level: str | None = None,
    available_levels: set[str] | None = None,
    model_by_level: dict[str, str] | None = None,
    caps=None,
    images: int = 0,
    needs_tools: bool = False,
    loaded_model: str | None = None,
    history: list | None = None,
    min_level: str | None = None,
    tool_schema_tokens: int = 0,
    reserved_output: int = 0,
) -> PowerDecision:
    """Decide el nivel de potencia para esta petición.

    - user_choice: 'auto' o un nivel concreto. Si es un nivel, manda (forzado).
    - hardware_max_level: tope que el equipo puede ejecutar.
    - available_levels: niveles que tienen un modelo asignado de verdad.
    - AME-010: model_by_level (ids reales), caps (id → {vision, tools, ctx_max}; se congela una vez), images, needs_tools,
      loaded_model, history, min_level, tool_schema_tokens y reserved_output alimentan a v2 (contrato en routing/contract.py).
      Con model_by_level real, v2 es estricto: sin nivel viable → `decision.no_viable` (level == "").
      `shadow: true` en routing.yaml ejecuta v2 una vez junto a v1 y lo registra sin cambiar la decisión.
    """
    choice = (user_choice or "auto").strip().lower()

    # Nivel forzado por el usuario
    if choice in LEVELS:
        lvl = _cap_by_hardware(choice, hardware_max_level)
        if available_levels and lvl not in available_levels:
            lvl = _nearest_available(lvl, available_levels)
        return PowerDecision(level=lvl, score=-1.0, forced=True,
                             reason=f"Nivel fijado manualmente: {lvl}.")

    # P23: Router v2 detrás de una bandera (config/routing.yaml → v2: true). Por defecto, v1 exactamente igual que antes.
    try:
        from app.core.routing import policy as _rpol
        _cfg = _rpol.load()
    except Exception:                                   # noqa: BLE001
        _cfg = {"v2": False}
    from app.core.routing import contract as _ct
    _ctx = _ct.RoutingContext(model_by_level=dict(model_by_level or {}), caps=caps, images=images, needs_tools=needs_tools,
                              loaded_model=loaded_model, history=history, min_level=min_level,
                              tool_schema_tokens=tool_schema_tokens, reserved_output=reserved_output)

    def _v2():
        from app.core.routing import route
        real = bool(_ctx.model_by_level)
        mbl = _ctx.model_by_level if real else {lv: lv for lv in (available_levels or LEVELS)}
        capsf = _ct.snapshot_caps(mbl, caps) if (caps and real) else None
        return route(prompt, model_by_level=mbl, caps=capsf, loaded_model=loaded_model, hardware_max_level=hardware_max_level,
                     images=images, needs_tools=needs_tools, history=history, cfg=_cfg, min_level=min_level,
                     tool_schema_tokens=tool_schema_tokens, reserved_output=reserved_output, strict=real)[0]

    if _cfg.get("v2"):
        return _v2()
    _shadow = bool(_cfg.get("shadow"))

    # Auto: estimar complejidad y mapear a nivel
    score = _complexity_score(prompt)
    lvl = _score_to_level(score)
    capped = _cap_by_hardware(lvl, hardware_max_level)
    if available_levels and capped not in available_levels:
        capped = _nearest_available(capped, available_levels)

    if score < 0.22:
        why = "petición breve y directa → potencia baja (rápido y eficiente)"
    elif score < 0.50:
        why = "petición de complejidad media → potencia media"
    elif score < 0.66:
        why = "tarea elaborada (razonamiento/código) → potencia alta"
    else:
        why = "tarea muy compleja → potencia máxima"
    if capped != lvl:
        why = (f"se estimó '{lvl}' pero se ajustó a '{capped}' "
               f"por el hardware o los modelos disponibles")

    dec = PowerDecision(level=capped, score=round(score, 2), forced=False, reason=why)
    if _shadow:                                           # AME-010: v2 en sombra, una sola pasada, sin afectar a la decisión
        try:
            dec.shadow = _ct.record_shadow(len(prompt or ""), capped, _v2(), _ctx)
        except Exception as e:                            # noqa: BLE001
            dec.shadow = _ct.record_shadow(len(prompt or ""), capped, PowerDecision(level="", score=0, forced=False, reason=""),
                                           _ctx, error=type(e).__name__)
    return dec


def _nearest_available(level: str, available: set[str]) -> str:
    """Devuelve el nivel disponible más cercano hacia abajo; si no, hacia arriba."""
    idx = LEVELS.index(level)
    for i in range(idx, -1, -1):
        if LEVELS[i] in available:
            return LEVELS[i]
    for i in range(idx + 1, len(LEVELS)):
        if LEVELS[i] in available:
            return LEVELS[i]
    return level


def fallback_chain(level: str, available_levels: set[str] | None = None) -> list[str]:
    """Cadena de niveles a probar si el actual no arranca por carga.

    Devuelve [nivel_actual, inferior_1, inferior_2, ...] hacia abajo. Si se pasan
    los niveles con modelo disponible, filtra a esos. Sirve para que el executor
    reintente con un modelo más ligero cuando el hardware/software no soporta la
    carga (out of memory, timeout, error del runtime), en vez de fallar.
    """
    if level not in LEVELS:
        level = "mid"
    idx = LEVELS.index(level)
    chain = [LEVELS[i] for i in range(idx, -1, -1)]   # actual y todos los inferiores
    if available_levels:
        chain = [l for l in chain if l in available_levels]
        if not chain:  # nada disponible hacia abajo: usa lo más cercano que haya
            chain = [_nearest_available(level, available_levels)]
    return chain


# ── Frases placeholder mientras se genera la respuesta ──────────────────────
# La UI las muestra durante la espera para que la experiencia sea fluida, en vez
# de anunciar cambios de nivel o gastar tokens del modelo en mensajes de estado.
# No se piden al modelo: son locales e instantáneas.
# Frases por idioma. Antes estaban solo en español, igual que las palabras que
# las activan: con la interfaz en inglés salían en español, y "create a file"
# no disparaba la frase de creación de archivo.
_FRASES = {
    "es": {
        "low": ["Un momento…", "Enseguida…"],
        "mid": ["Pensando…", "Dame un segundo…"],
        "high": ["Analizando con calma…", "Razonando la respuesta…"],
        "ultra": ["Esto requiere pensar a fondo…", "Procesando una tarea compleja…"],
        "fallback": "Ajustando para tu equipo…",
        "web": ["Construyendo la página web…", "Diseñando la página…"],
        "doc": ["Redactando el documento…"], "sheet": ["Montando la hoja de cálculo…"],
        "pdf": ["Generando el PDF…"], "edit": ["Aplicando los cambios…", "Editando el contenido…"],
        "organize": ["Organizando los archivos…"], "file": ["Creando el archivo…", "Preparando el archivo…"],
        "code": ["Escribiendo el código…", "Programando la solución…"],
    },
    "en": {
        "low": ["One moment…", "On it…"],
        "mid": ["Thinking…", "Give me a second…"],
        "high": ["Working through it…", "Reasoning it out…"],
        "ultra": ["This needs careful thought…", "Working on a complex task…"],
        "fallback": "Adjusting to your hardware…",
        "web": ["Building the web page…", "Designing the page…"],
        "doc": ["Drafting the document…"], "sheet": ["Building the spreadsheet…"],
        "pdf": ["Generating the PDF…"], "edit": ["Applying the changes…", "Editing the content…"],
        "organize": ["Organising the files…"], "file": ["Creating the file…", "Preparing the file…"],
        "code": ["Writing the code…", "Working out the solution…"],
    },
    "de": {
        "low": ["Einen Moment…"], "mid": ["Denke nach…"], "high": ["Analysiere…"],
        "ultra": ["Das braucht gründliches Nachdenken…"], "fallback": "Passe mich deiner Hardware an…",
        "web": ["Baue die Webseite…"], "doc": ["Verfasse das Dokument…"],
        "sheet": ["Erstelle die Tabelle…"], "pdf": ["Erzeuge das PDF…"],
        "edit": ["Wende die Änderungen an…"], "organize": ["Ordne die Dateien…"],
        "file": ["Erstelle die Datei…"], "code": ["Schreibe den Code…"],
    },
    "zh": {
        "low": ["稍等…"], "mid": ["思考中…"], "high": ["正在仔细分析…"],
        "ultra": ["这需要深入思考…"], "fallback": "正在适配你的硬件…",
        "web": ["正在构建网页…"], "doc": ["正在撰写文档…"], "sheet": ["正在制作表格…"],
        "pdf": ["正在生成 PDF…"], "edit": ["正在应用修改…"], "organize": ["正在整理文件…"],
        "file": ["正在创建文件…"], "code": ["正在编写代码…"],
    },
    "fr": {
        "low": ["Un instant…"], "mid": ["Réflexion…"], "high": ["Analyse en cours…"],
        "ultra": ["Cela demande une réflexion approfondie…"], "fallback": "Adaptation à ton matériel…",
        "web": ["Construction de la page web…"], "doc": ["Rédaction du document…"],
        "sheet": ["Création du tableur…"], "pdf": ["Génération du PDF…"],
        "edit": ["Application des modifications…"], "organize": ["Organisation des fichiers…"],
        "file": ["Création du fichier…"], "code": ["Écriture du code…"],
    },
    "ca": {
        "low": ["Un moment…"], "mid": ["Pensant…"], "high": ["Analitzant-ho amb cura…"],
        "ultra": ["Això demana pensar-hi a fons…"], "fallback": "Adaptant-me al teu maquinari…",
        "web": ["Construint la pàgina web…"], "doc": ["Redactant el document…"],
        "sheet": ["Creant el full de càlcul…"], "pdf": ["Generant el PDF…"],
        "edit": ["Aplicant els canvis…"], "organize": ["Organitzant els fitxers…"],
        "file": ["Creant el fitxer…"], "code": ["Escrivint el codi…"],
    },
}

# Palabras que indican qué se está pidiendo, en los cinco idiomas. El orden
# importa: lo más específico primero ("edita la web" es edición, no creación).
_CATEGORIAS = (
    ("web", ("página web", "pagina web", "html", "landing", "sitio web", "website",
             "web page", "webpage", "webseite", "网页", "site web", "page web")),
    ("doc", ("word", ".docx", "documento", "document", "dokument", "文档")),
    ("sheet", ("excel", ".xlsx", "hoja de cálculo", "spreadsheet", "tabelle", "表格", "tableur")),
    ("pdf", (".pdf", " pdf")),
    ("edit", ("modifica", "edita", "mejora", "cambia", "actualiza", "corrige", "modify",
              "edit ", "improve", "update", "fix ", "ändere", "bearbeite", "修改", "modifie", "corrige")),
    ("organize", ("borra", "elimina", "mueve", "renombra", "delete", "remove", "move ",
                  "rename", "lösche", "删除", "supprime", "renomme")),
    ("file", ("crea", "genera", "guarda", "archivo", "fichero", "create", "generate",
              "save", "file", "erstelle", "datei", "创建", "文件", "crée", "fichier")),
    ("code", ("código", "codigo", "script", "función", "funcion", "programa", "code",
              "function", "funktion", "代码", "fonction")),
)


def _idioma() -> str:
    import os
    lang = (os.environ.get("ANDROMEDA_LANGUAGE") or "en").lower()[:2]
    return lang if lang in _FRASES else "en"


def loading_phrase(level: str, *, downgraded: bool = False, prompt: str = "") -> str:
    """Frase de espera en el idioma de la interfaz.

    Si el mensaje sugiere una acción concreta (crear un archivo, una página
    web…) describe esa acción; si no, una frase acorde al nivel de potencia.
    Son locales e instantáneas: no se piden al modelo.
    """
    import random
    frases = _FRASES[_idioma()]
    if downgraded:
        return frases["fallback"]
    p = (prompt or "").lower()
    for categoria, claves in _CATEGORIAS:
        if any(k in p for k in claves):
            return random.choice(frases[categoria])
    return random.choice(frases.get(level, frases["mid"]))


def memory_budget_gb(total_vram_gb: float, ram_total_gb: float, swap_percent: float | None = None,
                     *, pressure_factor: float | None = None) -> float:
    """Memoria que un modelo puede ocupar sin pasar a swap: la de GPU/unificada si hay; si no, el 60 % de la RAM.

    Con swap ya alto (umbral en el yaml) el sistema está al límite: el presupuesto se reduce para no empeorarlo.
    En Apple Silicon (`pressure_factor` informado) el porcentaje de swap NO se mira —el fichero de swap de
    macOS es dinámico y ese porcentaje no mide nada—: manda la presión de memoria del sistema.
    """
    from app.providers.memory_profile import budget_cfg
    c = budget_cfg()                                # valores en config/hardware_policies.yaml → memory_budget
    base = total_vram_gb if total_vram_gb and total_vram_gb > 0 else (ram_total_gb or 0) * c["cpu_only_ram_fraction"]
    base *= c["headroom_fraction"]                  # holgura para el sistema, el KV cache y la propia app
    if pressure_factor is not None:
        base *= pressure_factor
    elif swap_percent is not None and swap_percent > c["swap_alert_percent"]:
        base *= c["swap_factor"]
    return round(base, 1)


def fit_level_to_memory(level: str, model_by_level: dict[str, str], budget_gb: float, estimate) -> str:
    """Baja de nivel mientras el modelo del nivel no quepa en `budget_gb` (`estimate(modelo) -> GB`).

    Si ninguno cabe se devuelve el más bajo que tenga modelo: mejor lento que no responder.
    """
    if budget_gb <= 0 or level not in LEVELS:
        return level
    idx = LEVELS.index(level)
    lowest = None
    for i in range(idx, -1, -1):
        lv = LEVELS[i]
        m = model_by_level.get(lv)
        if not m:
            continue
        lowest = lv
        try:
            need = float(estimate(m))
        except Exception:
            return level
        if need <= budget_gb:
            return lv
    return lowest or level
