"""
flags.py — Lectura de los toggles de configuración (Memoria, Visuales,
Ejecución de archivos, Red…) que el usuario activa/desactiva en Ajustes.

El frontend los guarda en ui_state.json vía /api/uistate (misma fuente que el
resto de ajustes). Aquí los leemos en el backend para GATEAR comportamiento real:
si "Generar memoria" está off, no extraemos; si "Permitir salida de red" está
off, no buscamos en la web; etc.

Cada flag tiene un valor por defecto sensato para que, si el archivo aún no
existe, el comportamiento sea el esperado.
"""
from __future__ import annotations

import json
from pathlib import Path

# Defaults: clave de uistate → valor por defecto.
_DEFAULTS: dict[str, bool | str] = {
    "andromeda_mem_autogenerate":      True,   # generar memoria del historial
    "andromeda_mem_llm_extract":       False,  # extractor con modelo pequeño en segundo plano (opt-in, §4.6)
    "andromeda_mem_conversation_search": True, # buscar y referenciar conversaciones
    # Guardar en memoria temas sensibles (salud, religión, política…). Activado por
    # defecto porque Pau pidió explícitamente que se recuerden objetivos como
    # "quiero bajar de peso"; al apagarlo se eliminan los ya guardados.
    "andromeda_mem_sensitive":          True,
    "andromeda_artifacts_enabled":     True,   # panel de artefactos
    "andromeda_inline_viz":            True,   # visualizaciones integradas
    "andromeda_strategy":              "auto",     # P11: auto | direct | react | plan_execute | reflexion
    "andromeda_code_mode":             False,  # P46: modo código experimental (solo high/ultra, herramientas de solo lectura)
    "andromeda_plugin_hooks":          False,  # P9: hooks de plugins (command/http) — apagados por defecto
    "andromeda_reader_subagent":       False,
    "andromeda_incidents":             False,  # P52: registro local de incidentes (opt-in)  # P10: resumir contenido externo largo con el subagente «lector» (cuesta una inferencia)
    "andromeda_prompt_order":          "classic",  # P5: classic | cache_friendly (experimento medible; no cambia el defecto)
    "andromeda_file_creation":         True,   # creación/edición de archivos
    "andromeda_actions_json":          False,  # P13: pedir acciones de archivo como JSON validado (format) cuando hay intención
    "andromeda_network_egress":        True,   # búsqueda web: activa por defecto;
                                              # el modo incógnito la desactiva
                                              # aparte, sin tocar este flag
    "andromeda_offline_mode":          False,
    # HAR-06: las trazas guardan estructura (tiempos, estrategia, especialistas) y NO contenido. Al encenderlo se guarda
    # el principio del prompt y los atributos de texto de los spans, saneados de secretos. docs/dev/har06-trazas.md
    "andromeda_trace_content":         False,
    # SEC-11 (decisión de producto, docs/dev/adr-sec11-arranques.md): descargar el modelo de embeddings es una salida de
    # red y necesita consentimiento: apagado de serie. Sin él la memoria funciona por palabras clave.
    "andromeda_embed_auto_download":   False,
    # SEC-11: la app de escritorio puede lanzar `ollama serve` (proceso LOCAL, sin red) si no responde. Visible en Ajustes.
    "andromeda_ollama_autostart":      True,  # «Sin red»: apaga búsqueda, fetch_url, actualizaciones y MCP remotos (§4.23-2)
    "andromeda_deep_research":         False,  # «Investigar» (5.3): opt-in, apagado por defecto
    "andromeda_model_fallback":        True,   # cambiar de modelo al fallar
    "andromeda_serve_production":      False,  # servir el modelo promovido a producción (registry)
    # NEW-109 (opcional, apagado): modelo EFICIENTE al que proponer el relevo tras la fase de plan ("" = nunca) y si se aplica sin preguntar.
    "andromeda_handoff_model":         "",
    "andromeda_handoff_auto":          False,
    "andromeda_topic_map":             False,  # NEW-80: mapa de temas sobre el índice existente (solo lectura, opt-in)
}


def _state_path(settings) -> Path:
    base = Path(getattr(settings, "memory_db_path", "data/memory.db")).parent
    return base / "ui_state.json"


_cache: dict = {}   # ruta → (mtime, datos)


def _load(settings) -> dict:
    """Estado de las capacidades. Se consulta varias veces por mensaje: se
    cachea y solo se vuelve a leer si el archivo cambió (por fecha de
    modificación), así que un cambio en Ajustes se ve al instante."""
    p = _state_path(settings)
    try:
        st = p.stat()
        mtime = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    guardado = _cache.get(str(p))
    if guardado and guardado[0] == mtime:
        return dict(guardado[1])
    try:
        datos = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    _cache[str(p)] = (mtime, datos)
    return dict(datos)


def get_flag(settings, key: str) -> bool:
    """Devuelve el valor booleano de un flag, con su default si no está fijado."""
    data = _load(settings)
    if key in data:
        v = data[key]
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes", "on")
        return bool(v)
    return _DEFAULTS.get(key, False)



def get_value(settings, key: str, choices: tuple[str, ...] | None = None) -> str:
    """Flags de texto (P5 orden del prompt, P11 estrategia): devuelve la cadena; si no es válida, el valor por defecto."""
    v = _load(settings).get(key, _DEFAULTS.get(key))
    d = _DEFAULTS.get(key)
    if not isinstance(v, str) or (choices and v not in choices):
        return d if isinstance(d, str) else ""
    return v
