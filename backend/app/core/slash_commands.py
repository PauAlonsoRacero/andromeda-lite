"""
slash_commands.py — Atajos de barra para el chat.

Inspirado en los slash commands de Claude Code: comandos cortos que el usuario
escribe al principio del mensaje y que se expanden a una instrucción completa
antes de llegar al modelo, o que ejecutan una acción de la app directamente.

Dos familias:
  • PROMPT: expanden a una instrucción ("/explica X" → prompt de explicación).
    El resto del mensaje se pasa como argumento.
  • ACTION: los interpreta el frontend/backend como una acción de la app
    (limpiar chat, listar skills…), no van al modelo.

Diseño deliberadamente declarativo: añadir un comando es añadir una entrada,
sin tocar la lógica de parseo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_CMD_RE = re.compile(r"^/([a-zA-Z][\w-]*)\s*(.*)$", re.S)


@dataclass
class SlashCommand:
    name: str
    description: str
    kind: str                    # "prompt" | "action"
    template: str = ""           # para kind="prompt"; {args} se sustituye
    aliases: tuple[str, ...] = ()


COMMANDS: dict[str, SlashCommand] = {}


def _add(cmd: SlashCommand) -> None:
    COMMANDS[cmd.name] = cmd
    for a in cmd.aliases:
        COMMANDS[a] = cmd


# ── Comandos que expanden a un prompt ───────────────────────────────────────
_add(SlashCommand(
    "explain", "Explica un concepto desde cero, con un ejemplo concreto.",
    "prompt", aliases=("explica",),
    template=("Explica esto desde cero, empezando por la intuición y usando un ejemplo "
              "concreto antes de generalizar. No asumas conocimiento previo:\n\n{args}")))

_add(SlashCommand(
    "review", "Revisa código en busca de bugs, seguridad y estilo.",
    "prompt", aliases=("revisa",),
    template=("Revisa este código. Para cada hallazgo indica severidad, ubicación, por qué "
              "es un problema y una corrección concreta. Si está bien, dilo:\n\n{args}")))

_add(SlashCommand(
    "debug", "Diagnostica un error de forma sistemática.",
    "prompt", aliases=("depura",),
    template=("Ayúdame a depurar esto de forma sistemática: reproduce el problema, aísla la "
              "causa y propón un arreglo de la causa raíz, no del síntoma. Si te falta "
              "información, pídemela:\n\n{args}")))

_add(SlashCommand(
    "test", "Escribe tests para el código dado.",
    "prompt", aliases=("tests",),
    template=("Escribe tests para este código. Cubre el camino feliz, los casos límite y los "
              "errores esperados. Usa el framework de test idiomático del lenguaje:\n\n{args}")))

_add(SlashCommand(
    "refactor", "Reestructura código sin cambiar su comportamiento.",
    "prompt", aliases=("refactoriza",),
    template=("Refactoriza este código sin cambiar su comportamiento observable. Muestra el "
              "resultado completo y explica qué garantiza que el comportamiento no cambia:"
              "\n\n{args}")))

_add(SlashCommand(
    "summarize", "Resume un texto largo en sus puntos clave.",
    "prompt", aliases=("resume",),
    template=("Resume esto en sus puntos clave. Sé concreto: conserva cifras, nombres y "
              "conclusiones. Sin relleno:\n\n{args}")))

_add(SlashCommand(
    "translate", "Traduce un texto conservando el tono.",
    "prompt", aliases=("traduce",),
    template=("Traduce este texto conservando el tono y el registro original. Si hay términos "
              "técnicos con traducción discutible, mantén el original entre paréntesis:"
              "\n\n{args}")))

_add(SlashCommand(
    "improve", "Mejora la redacción de un texto.",
    "prompt", aliases=("mejora",),
    template=("Mejora la redacción de este texto: más claro y más directo, mismo significado. "
              "Devuelve solo el texto mejorado:\n\n{args}")))

_add(SlashCommand(
    "sql", "Escribe u optimiza una consulta SQL.",
    "prompt",
    template=("Ayúdame con este SQL. Si es optimización, di qué índices harían falta y qué "
              "cuestan. Muestra siempre la consulta completa resultante:\n\n{args}")))

_add(SlashCommand(
    "commit", "Redacta un mensaje de commit para unos cambios.",
    "prompt",
    template=("Redacta un mensaje de commit para estos cambios. Primera línea imperativa y "
              "bajo 72 caracteres; cuerpo explicando el porqué si hace falta:\n\n{args}")))

# ── Comandos que ejecuta la app (no van al modelo) ──────────────────────────
# CODE-02: antes «clear» decía vaciar y no hacía nada; ahora empieza una conversación nueva y CONSERVA la actual (nada se borra).
_add(SlashCommand("clear", "Empieza una conversación nueva; la actual se conserva.", "action", aliases=("limpiar",)))
_add(SlashCommand("skills", "Muestra las skills disponibles.", "action"))
_add(SlashCommand("help", "Lista todos los comandos disponibles.", "action", aliases=("ayuda",)))
_add(SlashCommand("plan", "Abre o cierra el panel de progreso del agente.", "action"))
# I1: los ejecuta la interfaz (con argumentos): meta de la sesión, revisiones de solo lectura y recetas aprobadas del proyecto.
_add(SlashCommand("goal", "Fija una meta: el agente sigue hasta cumplirla o agotar el tope. Uso: /goal <condición>.", "action"))
_add(SlashCommand("code-review", "Revisa los cambios de git en solo lectura y propone arreglos con evidencia.", "action"))
_add(SlashCommand("simplify", "Busca simplificaciones en los cambios de git (solo lectura).", "action"))
_add(SlashCommand("security-review", "Revisa la seguridad de los cambios de git (solo lectura).", "action"))
_add(SlashCommand("run", "Arranca el proyecto con su receta aprobada (sigue pidiendo tu aprobación por comando).", "action"))
_add(SlashCommand("verify", "Verifica el proyecto con su receta aprobada (sigue pidiendo tu aprobación por comando).", "action"))


def parse(text: str) -> tuple[SlashCommand, str] | None:
    """Si el texto empieza por un comando conocido, devuelve (comando, argumentos)."""
    if not text or not text.lstrip().startswith("/"):
        return None
    m = _CMD_RE.match(text.strip())
    if not m:
        return None
    cmd = COMMANDS.get(m.group(1).lower())
    return (cmd, m.group(2).strip()) if cmd else None


def expand(text: str) -> str:
    """Expande un comando de tipo prompt. Si no aplica, devuelve el texto igual."""
    parsed = parse(text)
    if not parsed:
        return text
    cmd, args = parsed
    if cmd.kind != "prompt" or not args:
        return text
    return cmd.template.format(args=args)


def list_commands() -> list[dict]:
    """Lista de comandos únicos (sin alias duplicados), para la UI."""
    seen, out = set(), []
    for cmd in COMMANDS.values():
        if cmd.name in seen:
            continue
        seen.add(cmd.name)
        out.append({"name": cmd.name, "description": cmd.description, "kind": cmd.kind,
                    "aliases": list(cmd.aliases), "source": "builtin", "takes_args": cmd.kind == "prompt"})
    return sorted(out, key=lambda c: c["name"])


# ── CODE-02: catálogo único y aplicación al agente ──────────────────────────
# Regla de seguridad: un comando SOLO reescribe el texto que ve el modelo. No toca permisos, herramientas ni modos: lo que el
# agente quiera hacer después pasa por el mismo motor de permisos que si el usuario hubiera escrito la instrucción a mano.
# Los permisos se calculan con lo que el usuario ESCRIBIÓ (set_user_messages), nunca con el texto expandido.
SKILL_DESC_MAX = 160


def catalog(registry=None, mcp_prompts: list | None = None) -> dict:
    """Comandos integrados + skills invocables con /nombre + prompts de servidores MCP (`mcp_prompts`: lo que devuelve
    `MCPManager.prompts_catalog()`). Un nombre de skill que choca con un comando integrado NO lo tapa. Un prompt MCP es un comando
    de tipo `mcp_prompt`: la interfaz pide sus argumentos y vuelca el resultado como BORRADOR; el backend no lo expande ni lo envía."""
    builtin = list_commands()
    taken = set(COMMANDS)
    skills = []
    try:
        for sk in (registry.list_skills() if registry is not None else []):
            if sk.get("kind", "skill") != "skill" or sk["id"] in taken:
                continue
            skills.append({"name": sk["id"], "description": (sk.get("description") or "")[:SKILL_DESC_MAX], "kind": "skill",
                           "aliases": [], "source": "skill", "takes_args": True})
    except Exception:                                      # noqa: BLE001 - un registro roto no debe esconder los integrados
        skills = []
    from app.platform_support.mcp_names import command_name
    mcp_cmds, taken_names = [], taken | {c["name"] for c in skills}
    for srv in mcp_prompts or []:
        for p in srv.get("prompts", []):
            name = command_name(srv["server"], p["name"])
            if name in taken_names:
                continue
            taken_names.add(name)
            mcp_cmds.append({"name": name, "description": p["description"] or p["title"] or p["name"], "kind": "mcp_prompt",
                             "aliases": [], "source": "mcp", "takes_args": bool(p["arguments"]), "server": srv["server"],
                             "prompt": p["name"], "title": p["title"], "arguments": p["arguments"],
                             "trusted": bool(srv.get("trusted"))})
    from app.core import modes as _md
    modos = [{"name": m.name, "description": m.description, "kind": "mode", "aliases": [], "source": "mode", "takes_args": True,
              "version": m.version, "changes": list(m.changes), "unchanged": list(m.unchanged)}
             for m in _md.MODES.values() if m.enabled and m.name not in taken_names]
    return {"commands": builtin + sorted(skills, key=lambda c: c["name"]) + sorted(modos, key=lambda c: c["name"])
            + sorted(mcp_cmds, key=lambda c: c["name"]),
            "mcp_prompts": {"supported": True, "count": len(mcp_cmds)}}


def _modo(msgs: list):
    """(modo, args) si el último mensaje es del usuario y empieza por un modo de core/modes.py que no choca con un comando integrado."""
    from app.core import modes as _md
    r = _md.parse_user_mode(msgs)
    return r if r and r[0].name not in COMMANDS else None


def apply_to_messages(msgs: list, registry=None) -> tuple[list, dict | None]:
    """Devuelve (mensajes, info). Solo reescribe el ÚLTIMO mensaje de usuario si empieza por un comando con argumentos o por /skill.
    No modifica la lista original. info = {"name", "source"} o None."""
    idx = next((i for i in range(len(msgs) - 1, -1, -1) if isinstance(msgs[i], dict) and msgs[i].get("role") == "user"), None)
    if idx is None:
        return msgs, None
    text = str(msgs[idx].get("content") or "")
    new, info = text, None
    parsed = parse(text)
    if parsed:
        cmd, args = parsed
        if cmd.kind == "prompt" and args:
            new, info = cmd.template.format(args=args), {"name": cmd.name, "source": "builtin"}
    elif text.lstrip().startswith("/") and _modo(msgs):
        mode, margs = _modo(msgs)
        if margs:                                         # POST-MODE-01: solo cambia el texto del modelo, nunca permisos
            from app.core import modes as _md
            new, info = _md.apply(text, mode, margs), {"name": mode.name, "source": "mode", "version": mode.version}
    elif registry is not None and text.lstrip().startswith("/"):
        try:
            det = registry.resolve_detail(text) if hasattr(registry, "resolve_detail") else None
            sk, rest = (det["skill"], det["rest"]) if det else registry.resolve(text)
            if sk is None and det and det.get("ambiguous"):          # N41-006: no se elige en silencio entre plugins
                nombre = text.lstrip().split(None, 1)[0].lstrip("/")
                opciones = ", ".join(det["ambiguous"])
                new = (f"[Aviso: «/{nombre}» es ambiguo entre {opciones}. No se ha activado ninguna skill: pide al usuario "
                       f"que use el nombre completo (p. ej. /{det['ambiguous'][0]}).]\n\n{text}")
                info = {"name": nombre, "source": "skill_ambiguous", "ambiguous": list(det["ambiguous"])}
            elif sk is not None:
                body, _aviso = registry.body_for(sk) if hasattr(registry, "body_for") else (sk.body, "")
                new = f"[Skill activa: {sk.name}]\n{body}\n\n---\n\n{rest or sk.description}"
                info = {"name": sk.id, "source": "skill"}
        except Exception:                                  # noqa: BLE001
            new, info = text, None
    if info is None:
        return msgs, None
    out = list(msgs)
    out[idx] = {**msgs[idx], "content": new}
    return out, info
