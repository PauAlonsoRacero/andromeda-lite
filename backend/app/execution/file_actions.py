"""
Parser de acciones de archivo para modelos locales.

Los modelos pequeños no hacen "tool calling" estructurado de forma fiable, así
que Andromeda usa un protocolo simple y robusto basado en bloques de código:
la IA emite un bloque con una cabecera reconocible y el backend lo detecta,
lo ejecuta sobre el workspace y devuelve el resultado.

Formato que la IA debe emitir:

    ```andromeda:write path="notas/resumen.md"
    # Resumen
    contenido del archivo...
    ```

    ```andromeda:delete path="viejo.txt"
    ```

    ```andromeda:mkdir path="proyecto/src"
    ```

Acciones soportadas: write, mkdir, delete, move (move usa src/dst).

El parser es deliberadamente tolerante con el formato (comillas opcionales,
espacios) porque los modelos pequeños no son consistentes.
"""

from __future__ import annotations

from pathlib import Path
import logging
import os
import re
from dataclasses import dataclass

from app.core.workspace import Workspace, WorkspaceError

logger = logging.getLogger("andromeda.files")

try:
    from app.observability import diagnostics as diag
except Exception:                                        # pragma: no cover
    class _Nulo:                                         # el registro nunca es obligatorio
        @staticmethod
        def log(*a, **k): pass
        @staticmethod
        def is_enabled(): return False
    diag = _Nulo()


# Cabecera del bloque. Tolerante con lo que los modelos locales generan en la
# práctica. Acepta TODAS estas variantes para la misma acción:
#   ```andromeda:write path="x"      (formato canónico)
#   ```write path="x"                 (sin prefijo andromeda:)
#   :write path="x"                   (sin fence, con dos puntos)  ← caso real visto
#   andromeda:write path="x"          (sin fence)
# El cuerpo va hasta el cierre ``` si hubo fence, o hasta el final / doble salto.
_ACTIONS = "write|append|edit|mkdir|delete|move|copy|read"

_BLOCK_RE = re.compile(
    r"```\s*(?:andromeda)?:?\s*(?P<action>" + _ACTIONS + r")"
    r"(?P<attrs>[^\n]*)\n"
    r"(?P<body>.*?)```",
    re.DOTALL | re.IGNORECASE,
)

# Variante SIN fence de código: una línea que empieza por :write / andromeda:write
# / write seguida de path="...", y el cuerpo en las líneas siguientes hasta un
# fence de cierre, un nuevo bloque, o el final del texto.
_NOFENCE_RE = re.compile(
    r"^[ \t]*(?:andromeda)?:?[ \t]*(?P<action>" + _ACTIONS + r")\b"
    r"(?P<attrs>[^\n]*)\n"
    r"(?P<body>.*?)(?=\n```|\n[ \t]*(?:andromeda)?:?[ \t]*(?:" + _ACTIONS + r")\b|\Z)",
    re.DOTALL | re.IGNORECASE | re.MULTILINE,
)

# Acciones que pueden venir en UNA sola línea (sin cuerpo): mkdir/delete/move/
# copy/read siempre; edit cuando trae find=/replace= en los atributos.
_ONELINE_RE = re.compile(
    r"^[ \t]*(?:andromeda)?:?[ \t]*(?P<action>mkdir|delete|move|copy|read|edit)\b"
    r"(?P<attrs>[^\n]*)$",
    re.IGNORECASE | re.MULTILINE,
)

# Cualquier bloque de código (``` … ```): lo que haya dentro es DOCUMENTACIÓN/ejemplo, no una orden suelta (N42-002).
_FENCE_SPAN_RE = re.compile(r"```.*?```", re.DOTALL)

# atributos tipo  key="value"  o  key=value
_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"|(\w+)\s*=\s*(\S+)')


@dataclass
class FileAction:
    action: str
    attrs: dict
    body: str


@dataclass
class ActionResult:
    action: str
    ok: bool
    detail: str


def _parse_attrs(raw: str) -> dict:
    attrs: dict = {}
    for m in _ATTR_RE.finditer(raw or ""):
        if m.group(1) is not None:
            attrs[m.group(1).lower()] = m.group(2)
        else:
            attrs[m.group(3).lower()] = m.group(4)
    return attrs


MAX_BLOCKS_PER_RESPONSE = 20                      # P4: tope por respuesta (una respuesta con 200 bloques es un bug o un ataque)
_DENIALS: dict[str, object] = {}


def set_denials(conv_id: str, counter) -> None:
    """P4: el chat y el bucle del agente comparten contador de denegaciones por conversación."""
    _DENIALS[conv_id or ""] = counter


def denials_for(conv_id: str | None):
    from app.core.agent_loop import DenialCounter
    k = conv_id or ""
    if k not in _DENIALS:
        if len(_DENIALS) > 500:
            _DENIALS.pop(next(iter(_DENIALS)))
        _DENIALS[k] = DenialCounter()
    return _DENIALS[k]


_JSON_RE = re.compile(r"```andromeda:actions\s*\n(?P<body>.*?)```|^\s*(?P<body2>\{\s*\"acciones\"\s*:.*\})\s*$", re.S)
last_json_error: str | None = None


def nofence_compat() -> bool:
    return os.environ.get("ANDROMEDA_ACTIONS_NOFENCE", "1") != "0"


def find_actions(text: str) -> list[FileAction]:
    """Extrae todas las acciones de archivo presentes en el texto del modelo.

    Primero busca bloques con fence (```...```), y si no encuentra ninguno,
    cae a la variante sin fence (:write path=...). Así toleramos los formatos
    que los modelos locales generan de verdad, no solo el canónico.
    """
    text = text or ""
    actions: list[FileAction] = []
    spans: list[tuple[int, int]] = []
    # P13: camino principal = JSON validado con esquema (salida con `format` o bloque ```andromeda:actions). Si el JSON
    # existe pero no valida, NO se ejecuta nada a medias: `last_json_error` guarda el error exacto para el reintento.
    global last_json_error
    last_json_error = None
    mj = _JSON_RE.search(text)
    if mj:
        from app.execution import actions_schema
        acts, err = actions_schema.parse(mj.group("body") or mj.group("body2"))
        if err:
            last_json_error = err
            return []
        return actions_schema.to_file_actions(acts)[:MAX_BLOCKS_PER_RESPONSE]
    for m in _BLOCK_RE.finditer(text):
        actions.append(FileAction(
            action=m.group("action").lower(),
            attrs=_parse_attrs(m.group("attrs")),
            body=m.group("body"),
        ))
        spans.append((m.start(), m.end()))
    # N42-002: TODOS los caminos sin fence dependen de la bandera de compatibilidad (encendida por defecto: la variante se vio en
    # modelos locales reales; apagarla exige el camino JSON o el fence canónico). Y nunca se leen como órdenes los ejemplos que
    # aparecen dentro de un bloque de código.
    compat = nofence_compat()
    codigo = [(m.start(), m.end()) for m in _FENCE_SPAN_RE.finditer(text)] if compat else []

    def en_codigo(pos: int) -> bool:
        return any(a <= pos < b for a, b in codigo)
    # Si no hubo bloques con fence, intentar la variante sin fence (con cuerpo). P13.
    if not actions and compat:
        for m in _NOFENCE_RE.finditer(text):
            if en_codigo(m.start()):
                continue
            body = m.group("body")
            body = re.sub(r"\n?```\s*$", "", body)
            actions.append(FileAction(
                action=m.group("action").lower(),
                attrs=_parse_attrs(m.group("attrs")),
                body=body,
            ))
            spans.append((m.start(), m.end()))
    # Acciones de una sola línea (mkdir/delete/move/copy/read) que pueden no
    # haber sido capturadas (no llevan cuerpo). Solo añadimos las que no solapen.
    for m in (_ONELINE_RE.finditer(text) if compat else ()):
        s = m.start()
        if any(s >= bs and s < be for bs, be in spans) or en_codigo(s):
            continue  # ya cubierta por un bloque anterior, o es un ejemplo dentro de código
        attrs = _parse_attrs(m.group("attrs"))
        if "path" in attrs or "src" in attrs:
            actions.append(FileAction(
                action=m.group("action").lower(), attrs=attrs, body=""))
    return actions[:MAX_BLOCKS_PER_RESPONSE]


def has_actions(text: str) -> bool:
    """True si el texto contiene al menos una acción de archivo (cualquier variante)."""
    return bool(find_actions(text))


def _to_utf8(act: FileAction) -> bool:
    """30-nov: `to_utf8="true"` convierte explícitamente a UTF-8 un archivo Windows-1252/Latin-1 cuyo texto nuevo no cabe en él."""
    return str(act.attrs.get("to_utf8", "")).strip().lower() in ("1", "true", "yes", "si", "sí")


def execute_actions(text: str, ws: Workspace | None = None, actions: list[FileAction] | None = None) -> list[ActionResult]:
    """Ejecuta las acciones de archivo del texto del modelo."""
    """
    Detecta y ejecuta las acciones presentes en la respuesta del modelo.

    Devuelve una lista de resultados (uno por acción). El borrado se hace en
    modo reversible (papelera), nunca permanente desde el chat.
    """
    ws = ws or Workspace()
    results: list[ActionResult] = []

    for act in (actions if actions is not None else find_actions(text)):
        try:
            if act.action == "write":
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                # quitar un posible salto final que añaden los modelos
                body = act.body
                if body.endswith("\n"):
                    body = body[:-1]
                # Si la extensión es .docx/.xlsx/.pdf, generar el binario real
                # (un .txt renombrado a .docx no abre en Word).
                from app.docspec.builder import is_binary_doc, build_document
                if is_binary_doc(path):
                    try:
                        rel = ws.write_document(path, body).path     # con versión previa (§4.26)
                        aviso = ""
                        try:                                           # P27: QA programático (sin LibreOffice también)
                            from app.docspec.pipeline.qa import programmatic_checks
                            probs = programmatic_checks(None, ws.root / rel)
                            if probs:
                                aviso = " · Revisa: " + "; ".join(p["descripcion"] for p in probs[:3])
                        except Exception:                              # noqa: BLE001
                            pass
                        results.append(ActionResult("write", True,
                                                    f"Documento creado: {rel}{aviso}"))
                    except ImportError:
                        # Falta la librería → caer a texto plano, pero avisar
                        info = ws.write(path, body)
                        results.append(ActionResult("write", True,
                            f"Guardado como texto (falta librería para {path}): {info.path}"))
                    except Exception as de:
                        results.append(ActionResult("write", False,
                                                    f"Error creando documento {path}: {de}"))
                else:
                    info = ws.write(path, body, to_utf8=_to_utf8(act))
                    results.append(ActionResult("write", True,
                                                f"Archivo guardado: {info.path}"))

            elif act.action == "mkdir":
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                info = ws.mkdir(path)
                results.append(ActionResult("mkdir", True,
                                            f"Carpeta creada: {info.path}"))

            elif act.action == "delete":
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                res = ws.delete(path, permanent=False)
                results.append(ActionResult("delete", True,
                                            f"Movido a papelera: {res['deleted']}"))

            elif act.action == "move":
                src = act.attrs.get("src")
                dst = act.attrs.get("dst")
                if not src or not dst:
                    raise WorkspaceError("faltan 'src' y/o 'dst'")
                info = ws.move(src, dst)
                results.append(ActionResult("move", True,
                                            f"Movido a: {info.path}"))

            elif act.action == "append":
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                body = act.body
                if body.endswith("\n"):
                    body = body[:-1]
                prev = ws.read(path) if ws.exists(path) else ""
                # AUD-FILES-09: en un archivo CRLF lo añadido va con CRLF (antes quedaban finales de línea mezclados)
                crlf = prev.count("\r\n") * 2 > prev.count("\n")
                if crlf:
                    body = body.replace("\r\n", "\n").replace("\n", "\r\n")
                sep = "\r\n" if crlf else "\n"
                joined = (prev + (sep if prev and not prev.endswith("\n") else "") + body)
                info = ws.write(path, joined, to_utf8=_to_utf8(act))   # 30-nov: en la codificación del archivo
                results.append(ActionResult("append", True,
                                            f"Añadido a: {info.path}"))

            elif act.action == "edit":
                # Edición parcial: reemplaza un fragmento por otro sin reescribir
                # todo. Atributos: find="..." replace="..."  (o en el cuerpo,
                # separados por una línea '---' si el modelo lo pone así).
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                if not ws.exists(path):
                    raise WorkspaceError(f"no existe el archivo: {path}")
                find = act.attrs.get("find")
                replace = act.attrs.get("replace")
                # Permitir find/replace en el cuerpo: "buscar\n---\nreemplazar"
                if find is None and "\n---\n" in act.body:
                    find, replace = act.body.split("\n---\n", 1)
                    find = find.strip("\n")
                    replace = replace.rstrip("\n")
                if not find:
                    raise WorkspaceError("falta 'find' para editar")
                if replace is None:        # N42-003: antes `replace or ""` BORRABA el fragmento si faltaba; vacío solo si es explícito
                    raise WorkspaceError("falta 'replace' (usa replace=\"\" si quieres borrar el fragmento)")
                content = ws.read(path)
                # Mismo aplicador que la herramienta moderna: varias coincidencias sin all=true es un error, nunca «todas».
                from app.agent.edit_apply import EditError, apply_edit
                todas = str(act.attrs.get("all", "")).strip().lower() in ("1", "true", "yes", "si", "sí")
                try:
                    res = apply_edit(content, find, replace, all=todas)
                except EditError as exc:
                    raise WorkspaceError(f"{exc}" + (f" {exc.hint}" if getattr(exc, "hint", "") else "")) from exc
                if ws.read(path) != content:
                    raise WorkspaceError("el archivo cambió mientras se preparaba la edición: léelo de nuevo y repite")
                info = ws.write(path, res.text, to_utf8=_to_utf8(act))
                results.append(ActionResult("edit", True,
                                            f"Editado {info.path}: {res.replaced} reemplazo(s)"))

            elif act.action == "copy":
                src = act.attrs.get("src") or act.attrs.get("path")
                dst = act.attrs.get("dst")
                if not src or not dst:
                    raise WorkspaceError("faltan 'src' y/o 'dst'")
                if not ws.exists(src):
                    raise WorkspaceError(f"no existe el origen: {src}")
                info = ws.copy(src, dst)          # F7: binarios y carpetas incluidos
                results.append(ActionResult("copy", True,
                                            f"Copiado a: {info.path}"))

            elif act.action == "read":
                # La IA pide leer un archivo. No modifica nada; el resultado se
                # adjunta para que la UI lo muestre (y queda en el contexto).
                path = act.attrs.get("path")
                if not path:
                    raise WorkspaceError("falta 'path'")
                if not ws.exists(path):
                    raise WorkspaceError(f"no existe el archivo: {path}")
                content = ws.read(path)
                preview = content[:500] + ("…" if len(content) > 500 else "")
                results.append(ActionResult("read", True,
                                            f"Leído {path} ({len(content)} car.): {preview}"))

        except WorkspaceError as e:
            results.append(ActionResult(act.action, False, str(e)))
        except Exception as e:  # noqa: BLE001 — robustez frente a entradas raras
            results.append(ActionResult(act.action, False, f"error: {e}"))

    return results


def strip_action_blocks(text: str) -> str:
    """Elimina los bloques de acción del texto para mostrar una respuesta limpia."""
    return _BLOCK_RE.sub("", text or "").strip()


_TOOL_DE = {"write": "write_file", "mkdir": "make_dir", "delete": "delete_file", "move": "move", "append": "append_file",
            "edit": "edit_file", "copy": "copy", "read": "read_file"}


def _gate(acts: list[FileAction], ws: Workspace, tainted: bool, project_id: str | None, conv_id: str | None = None):
    """P6: cada bloque pasa por el guardarraíl único. Devuelve (a ejecutar, pendientes de aprobación, denegadas).
    P4: contador de denegaciones compartido con el bucle del agente; al llegar al tope se deja de evaluar y se pregunta."""
    from app.security import permissions as perm
    ok, pendientes, denegadas = [], [], []
    denials = denials_for(conv_id)
    root = getattr(ws, "root", None)

    def existe(p: str) -> bool:
        try:
            return (Path(root) / p).exists() if root else False
        except (OSError, ValueError):
            return False
    for a in acts:
        tool = _TOOL_DE.get(a.action, a.action)
        args = {**a.attrs, "body_sha": __import__("hashlib").sha256(a.body.encode()).hexdigest()}
        ctx = {"project": project_id or "", "ws": str(root or ""), "conv": conv_id or ""}
        call = perm.ToolCall("model", tool, args, taint=tainted, risk=perm.classify(tool, a.attrs, existe),
                             session=perm.current_session(), context=ctx)
        if denials.stop:
            break                                         # P4: parar y preguntar; lo que queda no se evalúa
        d = perm.check(call, project_root=root)
        if d.kind == "allow":
            denials.ok()
            ok.append(a)
        elif d.kind == "ask":
            perm.APPROVALS.request(d.digest, {"kind": "file_action", "action": a.action, "attrs": a.attrs, "body": a.body,
                                              "project_id": project_id, "tool": tool, "risk": d.risk, "reason": d.reason,
                                              "ctx": ctx, "taint": bool(tainted)})
            pendientes.append((a, d))
        else:
            denials.deny()
            denegadas.append((a, d))
    return ok, pendientes, denegadas


def approve_pending(digest: str) -> dict | None:
    """Ejecuta UNA acción pendiente que el usuario aprobó (dentro de su caducidad). None si no existe o caducó."""
    from app.security import permissions as perm
    p = perm.APPROVALS.pending(digest)
    if not p or p.get("kind") != "file_action":
        return None
    ws = None
    if p.get("project_id"):
        from app.memory.projects import project_root
        ws = Workspace(root=project_root(p["project_id"], create=True))
    # V2-SEC-01: se revalida contra la política de AHORA con el mismo contexto: si endureció (deny) o cambió, la aprobación vieja no vale.
    root = getattr(ws or Workspace(), "root", None)
    args = {**p["attrs"], "body_sha": __import__("hashlib").sha256(p["body"].encode()).hexdigest()}
    tool = p.get("tool") or _TOOL_DE.get(p["action"], p["action"])
    call = perm.ToolCall("model", tool, args, taint=bool(p.get("taint")), risk=perm.classify(tool, p["attrs"]), context=p.get("ctx") or {})
    dec = perm.revalidate(call, root)
    if dec.kind == "deny" or dec.digest != digest:
        return None
    if not perm.APPROVALS.approve(digest):
        return None
    perm.APPROVALS.consume(digest)
    r = execute_actions("", ws, [FileAction(p["action"], p["attrs"], p["body"])])[0]
    return {"action": r.action, "ok": r.ok, "detail": r.detail, "path": p["attrs"].get("path", "")}


def run_for_response(text: str, *, settings, incognito: bool,
                     project_id: str | None = None, tainted: bool = False, conv_id: str | None = None) -> list[dict]:
    """Ejecuta los bloques de archivo de una respuesta. Común a ambos caminos.

    Antes esto vivía solo en el camino streaming. La app de escritorio usa el
    otro camino (WKWebView no admite streaming), así que ahí el modelo emitía
    los bloques ```andromeda:write``` y nadie los ejecutaba: la creación de
    archivos no funcionaba en la aplicación principal.

    Devuelve el resumen que la interfaz muestra bajo el mensaje.
    """
    if incognito or not text:
        return []
    try:
        from app.platform_support.flags import get_flag
        if not get_flag(settings, "andromeda_file_creation"):
            diag.log("files", "creación de archivos desactivada en ajustes", level="warn")
            return []
        if not has_actions(text):
            return []
        ws = None
        if project_id:
            # En un proyecto, lo que el modelo crea o modifica queda dentro de él.
            from app.memory.projects import project_root
            ws = Workspace(root=project_root(project_id, create=True))
        acts = find_actions(text)
        permitidas, pendientes, denegadas = _gate(acts, ws or Workspace(), tainted, project_id, conv_id)
        resultados = execute_actions(text, ws, permitidas)
        parado = denials_for(conv_id).stop
        # La ruta permite abrir el archivo desde el chat (panel de vista previa).
        resumen = [{"action": r.action, "ok": r.ok, "detail": r.detail, "path": a.attrs.get("path", "")}
                   for a, r in zip(permitidas, resultados, strict=False)]
        resumen += [{"action": a.action, "ok": False, "needs_approval": True, "digest": d.digest, "risk": d.risk,
                     "detail": f"Pendiente de tu aprobación ({d.reason})", "path": a.attrs.get("path", "")}
                    for a, d in pendientes]
        resumen += [{"action": a.action, "ok": False, "detail": f"No se hizo: {d.reason}", "path": a.attrs.get("path", "")}
                    for a, d in denegadas]
        if parado:
            resumen.append({"action": "stop", "ok": False, "detail": f"Me detuve: {parado}. ¿Cómo quieres seguir?", "path": ""})
        diag.log("files", f"{len(resumen)} acciones de archivo ejecutadas",
                 data={"acciones": resumen},
                 level="success" if all(r["ok"] for r in resumen) else "warn")
        return resumen
    except Exception as exc:                              # noqa: BLE001
        logger.warning(f"file_actions falló: {exc}")
        diag.log("files", "fallo ejecutando acciones de archivo",
                 detail=str(exc), level="error")
        return []
