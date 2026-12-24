"""
Herramientas integradas (nativas) de Andromeda — sin Node ni npx.

El servidor MCP 'filesystem' oficial necesita Node.js, que mucha gente no tiene.
Para que crear/leer archivos funcione SIEMPRE de fábrica, implementamos esas
herramientas en Python puro y las registramos directamente en el MCPManager.

Seguridad: las operaciones se limitan a un directorio raíz seguro (el escritorio
del usuario o ANDROMEDA_WORKSPACE), nunca a todo el disco.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from app.mcp.protocol import MCPTool, MCPResult

SERVER_ID = "builtin-fs"


def _root() -> Path:
    """Directorio raíz permitido para operaciones de archivo.

    N3-004: UNA sola selección, la central (`core.workspace.get_workspace_root`: ANDROMEDA_WORKSPACE > carpeta elegida en
    Ajustes > ~/Desktop/Andromeda). Antes esta capa tenía la suya (Desktop o HOME) y las herramientas nativas operaban en
    una raíz distinta de la que veían la interfaz, el contexto y el desbordamiento a archivo; y sin Escritorio caía a HOME."""
    from app.core.workspace import get_workspace_root
    return get_workspace_root()


class PathOutsideWorkspace(ValueError):
    """La ruta pedida cae fuera del workspace."""


def _safe_path(raw: str) -> Path:
    """Resuelve una ruta DENTRO del root permitido o falla de forma explícita.

    F36: antes una ruta fuera del root se "reanclaba" en silencio a su nombre de
    archivo dentro del root, y la herramienta respondía "Archivo creado" con una
    ruta distinta de la pedida: el modelo creía haber escrito donde quería.
    Ahora se lanza PathOutsideWorkspace y el llamador devuelve un error claro.
    """
    root = _root().resolve()
    candidate = Path(raw).expanduser()
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        raise PathOutsideWorkspace(
            f"Ruta fuera del workspace: {raw!r}. Usa una ruta dentro de {root}."
        ) from None
    return resolved


def _ws():
    """Workspace sobre la raíz permitida: toda escritura pasa por el almacén de versiones."""
    from app.core.workspace import Workspace
    return Workspace(root=_root().resolve())


def builtin_tools() -> list[MCPTool]:
    """Devuelve las herramientas nativas (siempre disponibles)."""
    tools = [
        MCPTool(
            name="write_file",
            description="Crea o sobrescribe un archivo de texto con el contenido dado. Úsala para crear .txt, .md, .csv, código, etc.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Nombre o ruta del archivo (p.ej. 'numeros.txt')"},
                    "content": {"type": "string", "description": "Contenido completo del archivo"},
                },
                "required": ["path", "content"],
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="read_file",
            description="Lee y devuelve el contenido de un archivo de texto.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Nombre o ruta del archivo"},
                    "offset": {"type": "integer", "description": "Línea inicial (empieza en 1). Opcional: para leer tramos de archivos grandes"},
                    "limit": {"type": "integer", "description": "Nº máximo de líneas a devolver (con offset). Opcional"},
                },
                "required": ["path"],
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="list_files",
            description="Lista los archivos y carpetas del directorio de trabajo (o de una subcarpeta).",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Subcarpeta opcional"}},
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="delete_file",
            description="Borra un archivo (o una carpeta vacía) del directorio de trabajo.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Archivo o carpeta a borrar"}},
                "required": ["path"],
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="append_file",
            description="Añade contenido al final de un archivo existente (lo crea si no existe).",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Archivo a modificar"},
                    "content": {"type": "string", "description": "Texto a añadir al final"},
                },
                "required": ["path", "content"],
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="edit_file",
            description="Modifica un archivo reemplazando un texto por otro (buscar y reemplazar). Útil para editar sin reescribir todo.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Archivo a editar"},
                    "find": {"type": "string", "description": "Texto exacto a buscar"},
                    "replace": {"type": "string", "description": "Texto que lo sustituye"},
                },
                "required": ["path", "find", "replace"],
            },
            server_id=SERVER_ID,
        ),
        MCPTool(
            name="make_dir",
            description="Crea una carpeta (y las intermedias que falten) dentro del directorio de trabajo.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Ruta de la carpeta a crear"}},
                "required": ["path"],
            },
            server_id=SERVER_ID,
        ),
    ]
    # run_command es POTENTE y potencialmente peligrosa: solo se ofrece si el
    # usuario la habilita explícitamente (ANDROMEDA_ALLOW_SHELL=1). Por defecto
    # NO está disponible, para no dar ejecución de comandos sin consentimiento.
    if os.environ.get("ANDROMEDA_ALLOW_SHELL") == "1":
        tools.append(MCPTool(
            name="run_command",
            description="Ejecuta UN comando de terminal sin shell (lista blanca: ls, cat, echo, pwd, date, whoami, python3 script.py, etc.) en el directorio de trabajo. No admite |, &, ;, <, >, saltos de línea, código en línea (-c/-e), instalaciones ni rutas fuera del workspace.",
            input_schema={
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Comando a ejecutar"}},
                "required": ["command"],
            },
            server_id=SERVER_ID,
        ))
    return tools


def _ok(tool, text):
    return MCPResult(tool_name=tool, server_id=SERVER_ID, content=[{"type": "text", "text": text}])

def _err(tool, msg):
    return MCPResult(tool_name=tool, server_id=SERVER_ID, content=[], is_error=True, error_msg=msg)


# Comandos permitidos para run_command (lista blanca de solo lectura/inocuos).
_SAFE_COMMANDS = {
    "ls", "dir", "cat", "type", "echo", "pwd", "cd", "date", "whoami",
    "head", "tail", "wc", "find", "grep", "python", "python3", "node", "pip",
}
# Operadores de shell: no hay shell, así que llegarían al programa como texto; se rechazan para que no haya sorpresas.
_SHELL_META = re.compile(r"[|&;<>`\r\n]|\$\(")


async def call_builtin(tool_name: str, arguments: dict) -> MCPResult:
    """Ejecuta una herramienta nativa. Devuelve MCPResult."""
    try:
        if tool_name == "write_file":
            path = _safe_path(arguments.get("path", "archivo.txt"))
            content = arguments.get("content", "")
            _ws().write(path.relative_to(_root().resolve()).as_posix(), content)   # versión previa + atómico
            return _ok(tool_name, f"Archivo creado: {path} ({len(content)} caracteres)")

        if tool_name == "read_file":
            path = _safe_path(arguments.get("path", ""))
            offset = limit = None
            if arguments.get("offset") or arguments.get("limit"):
                try:
                    offset = max(1, int(arguments.get("offset") or 1))
                    limit = max(1, min(int(arguments.get("limit") or 200), 2000))
                except (TypeError, ValueError):
                    return _err(tool_name, "offset y limit deben ser números enteros")
            from app.core.workspace import WorkspaceError
            try:
                # N3-005: lectura mediada (rutas reservadas/sensibles, cuota por archivo) e incremental (no carga el archivo entero)
                txt, meta = _ws().read_range(path.relative_to(_root().resolve()).as_posix(), offset, limit, max_chars=10000)
            except WorkspaceError as exc:
                if "no existe el archivo" in str(exc):
                    return _err(tool_name, f"Not found: {path}")
                return _err(tool_name, str(exc))
            if meta:
                return _ok(tool_name, f"[líneas {meta['ini']}-{meta['fin']} de {meta['total']}]\n" + txt)
            return _ok(tool_name, txt)

        if tool_name == "list_files":
            base = _safe_path(arguments["path"]) if arguments.get("path") else _root()
            if not base.exists():
                return _err(tool_name, f"Not found: {base}")
            entries = []
            from app.core.workspace import _RESERVED_DIRS
            for f in sorted(base.iterdir()):
                if f.name in _RESERVED_DIRS:                 # N3-005: papelera e historial internos no se anuncian
                    continue
                entries.append(f"{f.name}/" if f.is_dir() else f.name)
            return _ok(tool_name, "\n".join(entries) or "(vacío)")

        if tool_name == "delete_file":
            path = _safe_path(arguments.get("path", ""))
            if not path.exists():
                return _err(tool_name, f"Not found: {path}")
            rel = path.relative_to(_root().resolve()).as_posix()
            if path.is_dir() and not path.is_symlink() and any(path.iterdir()):
                return _err(tool_name, f"La carpeta no está vacía: {path}. Borra antes su contenido.")
            # N3-006: archivos Y carpetas vacías van a la papelera (reversible): el permiso lo trata como «modify» por eso.
            r = _ws().delete(rel)
            return _ok(tool_name, f"Borrado (a la papelera, reversible): {path} [trash_id={r.get('trash_id', '')}]")

        if tool_name == "append_file":
            path = _safe_path(arguments.get("path", ""))
            content = arguments.get("content", "")
            rel = path.relative_to(_root().resolve()).as_posix()
            from app.platform_support.text_encoding import decode_lossy      # 30-nov: Windows-1252/Latin-1 se conservan (antes «�» y UTF-8)
            previo = decode_lossy(path.read_bytes()) if path.is_file() else ""
            _ws().write(rel, previo + content)
            return _ok(tool_name, f"Añadido a {path} ({len(content)} caracteres)")

        if tool_name == "edit_file":
            path = _safe_path(arguments.get("path", ""))
            if not path.exists():
                return _err(tool_name, f"Not found: {path}")
            find = arguments.get("find", "")
            replace = arguments.get("replace", "")
            from app.platform_support.text_encoding import decode_lossy      # 30-nov: misma codificación al leer y al reescribir
            txt = decode_lossy(path.read_bytes())
            if find not in txt:
                return _err(tool_name, f"No se encontró el texto a reemplazar en {path}")
            n = txt.count(find)
            _ws().write(path.relative_to(_root().resolve()).as_posix(), txt.replace(find, replace))
            return _ok(tool_name, f"Editado {path}: {n} reemplazo(s)")

        if tool_name == "make_dir":
            path = _safe_path(arguments.get("path", ""))
            path.mkdir(parents=True, exist_ok=True)
            return _ok(tool_name, f"Carpeta creada: {path}")

        if tool_name == "run_command":
            if os.environ.get("ANDROMEDA_ALLOW_SHELL") != "1":
                return _err(tool_name, "Ejecución de comandos deshabilitada. Actívala con ANDROMEDA_ALLOW_SHELL=1.")
            cmd = (arguments.get("command") or "").strip()
            if not cmd:
                return _err(tool_name, "Comando vacío.")
            # A2: NUNCA un shell. Un solo camino de ejecución: agent/commands.py (exec sin shell, entorno mínimo,
            # aislamiento del SO si lo hay). Aquí no hay diálogo de aprobación por comando, así que todo lo que
            # `assess_command` considera arriesgado (código en línea, red, instalaciones, rutas fuera, claves) se rechaza.
            if _SHELL_META.search(cmd):
                return _err(tool_name, "Sin shell: no se admiten |, &, ;, <, >, `, $( ) ni saltos de línea. Un comando por llamada.")
            from app.execution import commands as _cmds
            from app.execution.tools import ToolError
            try:
                argv = _cmds.parse_command(cmd)
                if argv[0].lower() not in _SAFE_COMMANDS:
                    return _err(tool_name, f"Comando '{argv[0]}' no está en la lista blanca. Permitidos: {', '.join(sorted(_SAFE_COMMANDS))}")
                veredicto = _cmds.assess_command(argv)
                motivos = veredicto["blocked"] + veredicto["warnings"]
                if motivos:
                    return _err(tool_name, "Comando rechazado (requeriría aprobación humana): " + "; ".join(motivos))
                code, out, timed_out = await _cmds.run_argv(argv, _root(), timeout=15)
            except ToolError as exc:
                return _err(tool_name, str(exc))
            if timed_out:
                return _err(tool_name, "El comando tardó más de 15s y se canceló.")
            return _ok(tool_name, out[:5000] or "(sin salida)")

    except OSError as exc:
        import errno
        if exc.errno == errno.ENOSPC:
            return _err(tool_name, "No queda espacio en disco. Libera espacio y reintenta.")
        if exc.errno in (errno.EACCES, errno.EPERM):
            return _err(tool_name, "Permiso denegado para esa ruta. Prueba con otra carpeta del workspace.")
        if exc.errno == errno.EROFS:
            return _err(tool_name, "The file system is read-only at that path.")
        return _err(tool_name, f"Error de archivo: {exc.strerror or str(exc)}")
    except PathOutsideWorkspace as exc:
        return _err(tool_name, str(exc))
    except Exception as exc:
        return _err(tool_name, str(exc))
    return _err(tool_name, f"Herramienta nativa desconocida: {tool_name}")
