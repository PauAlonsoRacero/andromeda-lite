"""loop_support.py — piezas sin estado del bucle agéntico (DBG-052: extraídas de loop.py sin cambiar comportamiento).

Cancelación esperable (HAR-A08), resultado del turno, esquema/indicaciones del modo `structured`, canal lateral de cuerpos (HAR-A10),
protocolo de texto, «promete y no hace» y avisos al modelo. `app.agent.loop` las re-exporta: importa desde allí o desde aquí.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import re
from dataclasses import dataclass, field

from app.providers.tool_parse import ModelReply
from app.providers.structured_tools import SIDE_CHANNEL_MIN_CHARS, _structured_hint as _structured_hint, _structured_schema as _structured_schema

class CancelFlag:
    """HAR-A08: bandera de cancelación que además se puede ESPERAR. `set()` despierta al instante a quien espere (`wait()`), de modo
    que el bucle corta la llamada al modelo (la petición HTTP a Ollama se cierra al cancelar la tarea) o la herramienta en curso sin
    esperar a que terminen. Se puede activar desde otro hilo. Sigue siendo compatible con el uso antiguo (`is_set()`)."""

    def __init__(self) -> None:
        self._set = False
        self._waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop]] = []

    def set(self) -> None:
        self._set = True
        waiters, self._waiters = self._waiters, []
        for ev, lp in waiters:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is lp:
                ev.set()
            elif not lp.is_closed():
                lp.call_soon_threadsafe(ev.set)

    def is_set(self) -> bool:
        return self._set

    async def wait(self) -> None:
        if self._set:
            return
        ev = asyncio.Event()
        item = (ev, asyncio.get_running_loop())
        self._waiters.append(item)
        try:
            if self._set:                                # se activó entre la comprobación y el registro
                return
            await ev.wait()
        finally:                                         # sin fuga: el waiter se retira siempre (terminó la llamada o se canceló)
            try:
                self._waiters.remove(item)
            except ValueError:
                pass


class Cancelled(Exception):
    """HAR-A08: la tarea en curso (modelo o herramienta) se cortó porque el usuario canceló."""


async def cancellable(coro, cancel: CancelFlag):
    """Ejecuta `coro` y lo cancela en cuanto se active `cancel` (sin esperar a que termine). Lanza `Cancelled`."""
    if cancel.is_set():
        coro.close()
        raise Cancelled()
    task = asyncio.ensure_future(coro)
    waiter = asyncio.ensure_future(cancel.wait())
    try:
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        task.cancel()
        waiter.cancel()
        raise
    if task in done:
        waiter.cancel()
        return task.result()
    task.cancel()
    try:
        await task
    except BaseException:                                # noqa: BLE001 — lo que pase dentro al cancelar ya no importa
        pass
    raise Cancelled()


# HAR-A12: paso en curso de ESTA tarea asyncio (cada lectura en paralelo lleva el suyo).
_STEP: contextvars.ContextVar[dict | None] = contextvars.ContextVar("andromeda_step", default=None)
STEP_EVENT_TYPES = ("tool_start", "tool")

SHOWN_CHARS = 300
SHOWN_CMD_HEAD, SHOWN_CMD_TAIL = 1200, 2800


def step_preview(name: str, res: str) -> str:
    """Lo que la interfaz recibe del resultado de un paso. La salida de un comando se lee: principio y final (ahí están los errores)."""
    if name != "run_command" or len(res) <= SHOWN_CMD_HEAD + SHOWN_CMD_TAIL:
        return res if name == "run_command" else res[:SHOWN_CHARS]
    return res[:SHOWN_CMD_HEAD] + "\n[…]\n" + res[-SHOWN_CMD_TAIL:]


@dataclass
class AgentResult:
    text: str
    rounds: int
    cancelled: bool = False
    hit_limit: bool = False
    stop_reason: str | None = None          # rounds | tokens | time | loop | tool_errors
    events: list[dict] = field(default_factory=list)


def gramatica_args_activa(*, perfil_flag: bool, tool_mode: str, caps: dict | None) -> tuple[bool, str]:
    """AND-91 · DECISIÓN DOCUMENTADA de cuándo activar `gramatica_args` (la gramática fija los argumentos de cada herramienta).
    Se activa SOLO si se cumplen las cuatro:
      1. el perfil del modelo la propone con evidencia del banco (`perfil_flag`; HARNESS-RONDA2: `argumentos_invalidos` medidos);
      2. el modo de herramientas es `structured` (en `native` Ollama no admite `format` junto a `tools` de forma fiable);
      3. el backend declara `constrained` (`backend_capabilities(b)["constrained"]["supported"]`), si no, cae al validador;
      4. (no es una condición de este punto) el validador local AND-46 sigue ejecutándose siempre: la restricción reduce errores
         de forma, no comprueba semántica ni que los argumentos sean verdaderos.
    Por defecto está APAGADA: restringir en exceso puede degradar el razonamiento de modelos pequeños; se comprueba por modelo con el
    banco (`python -m eval.harness_multi --restriccion-sim` prueba la fontanería; la medición real con modelo es con --models).
    Devuelve (activa, motivo)."""
    if not perfil_flag:
        return False, "el perfil del modelo no la propone (sin evidencia medida)"
    if tool_mode != "structured":
        return False, "solo aplica en modo structured"
    if not ((caps or {}).get("constrained") or {}).get("supported"):
        return False, "el backend no declara generación restringida: se usa el validador local"
    return True, "perfil con evidencia + structured + backend con restricción"


# HAR-A10: canal lateral para cuerpos de archivo en el modo `structured`. Con `format` (gramática JSON) un archivo grande dentro de una
# cadena JSON se corta o rompe el escape con modelos débiles. El modelo puede poner `"content": "@cuerpo:<id>"` y el bucle le pide ese
# cuerpo en una llamada aparte SIN gramática, como texto plano. El umbral es HIPÓTESIS (a medir con HAR-A11 / HAR-05).
BODY_REF_RE = re.compile(r"^@(?:cuerpo|body):([\w.-]{1,40})$")
BODY_PROMPT = ("Escribe ahora SOLO el contenido completo de «{path}» (referencia {ref}), tal cual irá en el archivo: sin JSON, sin "
               "explicaciones y sin bloque ``` alrededor.")


def body_refs(calls: list[dict]) -> list[tuple[int, str, str]]:
    """[(índice de llamada, clave del argumento, id)] de los argumentos que apuntan al canal lateral."""
    out = []
    for i, c in enumerate(calls):
        a = c.get("arguments") if isinstance(c.get("arguments"), dict) else {}
        for k, v in a.items():
            m = BODY_REF_RE.match(v.strip()) if isinstance(v, str) else None
            if m:
                out.append((i, k, m.group(1)))
    return out


def json_roto(texto: str) -> bool:
    """True si parece un objeto JSON del modo estructurado que no se puede leer (cortado o con comillas sin escapar). Q5: antes
    se trataba como la respuesta final y el usuario veía JSON a medias en vez de que el agente lo repitiera."""
    t = (texto or "").lstrip()
    if not t.startswith("{") or '"tool_calls"' not in t and '"message"' not in t:
        return False
    try:
        json.loads(t)
        return False
    except (ValueError, TypeError):
        return True


TRUNCADA_NUDGE = ("Tu respuesta anterior se cortó por el {limite} y no llegó entera. No la repitas: si estabas escribiendo un archivo "
                  "grande, escríbelo en partes (write_file con la primera parte y después edit_file para añadir el resto); si era la "
                  "respuesta al usuario, termina ahora de forma breve.")

JSON_ROTO_NUDGE = ("Tu respuesta anterior no era un JSON válido (se cortó o tiene comillas sin escapar dentro de una cadena). Repítela "
                   "como JSON válido. Si estás escribiendo un archivo grande, escríbelo en partes: primero write_file con la estructura y "
                   "después edit_file para añadir el resto; escapa las comillas dobles (\\\") y los saltos de línea (\\n) dentro de las cadenas.")


_TEXT_MAP = {"write": "write_file", "mkdir": None, "delete": "delete", "move": "move", "copy": "copy"}


def parse_text(content: str) -> ModelReply:
    """Bloques ```andromeda:write …``` → llamadas a herramientas (reutiliza el analizador de file_actions)."""
    from app.execution.file_actions import find_actions, strip_action_blocks
    calls = []
    for act in find_actions(content or ""):
        a = act.attrs
        if act.action == "write" and a.get("path"):
            body = act.body[:-1] if act.body.endswith("\n") else act.body
            calls.append({"name": "write_file", "arguments": {"path": a["path"], "content": body}})
        elif act.action == "delete" and a.get("path"):
            calls.append({"name": "delete", "arguments": {"path": a["path"]}})
        elif act.action in ("move", "copy") and a.get("src") and a.get("dst"):
            calls.append({"name": act.action, "arguments": {"src": a["src"], "dst": a["dst"]}})
        elif act.action == "read" and a.get("path"):
            calls.append({"name": "read_file", "arguments": {"path": a["path"]}})
    return ModelReply(content=strip_action_blocks(content or "").strip() if calls else (content or ""), tool_calls=calls)


_NO_ADMITE_TOOLS_RE = re.compile(r"no admite herramientas|does not support tools|tools? (are|is) not supported", re.I)


def _a_estructurado(messages: list[dict]) -> list[dict]:
    """Historial del modo nativo → el que espera el modo estructurado (llamadas como JSON, resultados como mensaje de usuario)."""
    out: list[dict] = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = [{"name": (c.get("function") or c).get("name"), "arguments": (c.get("function") or c).get("arguments")}
                     for c in m["tool_calls"]]
            out.append({"role": "assistant", "content": m.get("content") or json.dumps(calls, ensure_ascii=False, default=str)})
        elif m.get("role") == "tool":
            out.append({"role": "user", "content": f"Resultados de las herramientas:\n[{m.get('tool_name') or 'herramienta'}]\n{m.get('content')}"})
        else:
            out.append(m)
    return out

# ── «Promete y no hace» (registro de Pau, 06/11/2026) ──────────────────────────────────────────────────────────────────────
# Con gemma3:27b el agente respondía «Estoy reescribiendo el HTML… Te notificaré cuando esté lista» SIN llamar a ninguna herramienta
# y el trabajo terminaba ahí: no hay segundo plano, así que no se hacía nada. Si la respuesta final promete trabajo futuro, se le
# devuelve el turno UNA vez para que lo haga ahora o diga qué le falta.
_PROMESA_RE = re.compile(
    r"\b(te (avisar|notificar|informar|escribir)é|te lo (envío|mando|paso) (luego|después|en breve)|cuando (esté|este|termine|acabe)"
    r"( lista| listo| list[oa]s)?[,.]? te|llevará (un )?(rato|tiempo|unos minutos)|en (unos minutos|breve)|un momento,? (por favor|estoy)"
    r"|estoy (reescribiendo|actualizando|trabajando en|creando|añadiendo|buscando|mejorando|preparando|generando|modificando|corrigiendo|editando)"
    r"|voy a (reescribir|crear|añadir|buscar|mejorar|actualizar|generar|preparar|modificar|corregir|editar|escribir)"
    r"|(reemplazaré|actualizaré|corregiré|añadiré|crearé|reescribiré|mejoraré|generaré|modificaré|editaré|buscaré)"
    r"|i will (now )?(update|create|rewrite|add|search|fix|write|generate)|i'll (now )?(update|create|rewrite|add|search|fix|write|generate)"
    r"|i'?m (now )?(working on|updating|rewriting|creating|adding|searching|fixing|generating)|i will (let you know|notify you))",
    re.I)

PROMESA_NUDGE = ("No hay segundo plano: lo que no hagas en esta respuesta no se hará. Has descrito trabajo que vas a hacer, pero no has "
                 "llamado a ninguna herramienta. Hazlo AHORA con las herramientas (write_file, edit_file, fetch_url, web_search…). "
                 "Si de verdad ya terminaste, responde con el resumen final de lo que HAS hecho, sin prometer nada; si te falta algo, "
                 "di exactamente qué.")


PROMESA_NUDGE_2 = ("SEGUNDO AVISO: otra vez has anunciado trabajo sin llamar a ninguna herramienta. Esta respuesta DEBE ser una llamada "
                   "a herramienta ({ejemplo}). Si no puedes hacerlo, responde solo con lo que falta y por qué, sin prometer nada.")


def promesa_ejemplo(tool_mode: str, nombres: list[str]) -> str:
    """Ejemplo concreto de llamada en el formato del modo (los modelos que prometen suelen no saber CÓMO llamar)."""
    n = next((x for x in ("write_file", "edit_file", "apply_patch", "fetch_url", "web_search") if x in nombres), (nombres or ["herramienta"])[0])
    if tool_mode == "structured":
        return '{"message": "", "tool_calls": [{"name": "' + n + '", "arguments": {...}}]}'
    if tool_mode == "text":
        return "un bloque de acción del protocolo de texto"
    return f"usa la llamada a función «{n}» del sistema de herramientas, no la describas en texto"


def promete_sin_hacer(texto: str, lang: str | None = None) -> bool:
    """True si el texto anuncia trabajo futuro («estoy reescribiendo…», «te notificaré…»). HAR-A04: patrones por idioma
    (es, en, ca, fr, de, zh) en `agent/promesa.py`; `_PROMESA_RE` (es/en) se conserva por compatibilidad."""
    from app.agent.promesa import promete
    return bool(_PROMESA_RE.search(texto or "")) or promete(texto, lang)


PLAN_PENDIENTE_NUDGE = ("Vas a terminar, pero tu plan tiene pasos sin hacer: {pend}. No hay segundo plano. Hazlos AHORA con las "
                        "herramientas, o márcalos como hechos (con su evidencia) u omitidos y explica por qué.")


# El estimador por defecto cuenta 4,0 caracteres/token; el diagnóstico real (lfm2.5:24b, 11 llamadas) midió ~3,45 con JSON de herramientas
# incluido, es decir ~16 % más tokens de los estimados. Margen conservador hasta que la calibración por muestras lo corrija.
ESTIMADOR_OPTIMISTA = 1.16
