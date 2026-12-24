"""selftest_features.py — escenarios funcionales de TODAS las áreas de la app (ajustes, chats, skills, memoria, archivos, proyectos,
código, agente, alertas, A/B, documentos, búsqueda, laboratorio…). Cada uno es seguro: usa datos con marca y los borra."""
from __future__ import annotations

import asyncio
import base64
import shutil
import tempfile
import time
from pathlib import Path

from app.diagnostics.selftest import FAIL, OK, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

Z = "zzselftest"


async def call(x: Ctx, method: str, path: str, json=None, params=None, timeout: float = 60):
    r = await x.c.request(method, path, json=json, params=params, timeout=timeout)
    try:
        d = r.json()
    except ValueError:
        d = r.text
    return r.status_code, d


class Trace:
    """Acumula las llamadas de un escenario y decide el estado: 5xx/excepción = fallo; 4xx inesperado = aviso de contrato."""

    def __init__(self):
        self.parts: list[str] = []
        self.bad5 = False
        self.warn: list[str] = []
        self.data: dict = {}

    def add(self, label: str, code: int, ok=(200, 201, 202, 204), note: str = "") -> bool:
        self.parts.append(f"{label}={code}")
        if code >= 500:
            self.bad5 = True
            return False
        if code not in ok:
            self.warn.append(f"{label}: HTTP {code}{(' ' + note) if note else ''}")
            return False
        return True

    def check(self, label: str, cond: bool) -> bool:
        self.parts.append(f"{label}={'OK' if cond else 'NO'}")
        if not cond:
            self.warn.append(f"{label} no se cumple")
        return cond

    def result(self) -> dict:
        st = FAIL if self.bad5 else (WARN if self.warn else OK)
        det = " · ".join(self.parts) + (f" — {'; '.join(self.warn)}" if self.warn else "")
        return {"status": st, "detail": det[:580], **self.data}


def _txt(d) -> str:
    return d if isinstance(d, str) else str(d)


async def ajustes(x: Ctx) -> Trace:
    t = Trace()
    c, d = await call(x, "GET", "/api/settings/keep-alive")
    t.add("keep-alive GET", c)
    if c == 200 and isinstance(d, dict) and d.get("keep_alive") is not None:
        t.add("keep-alive PUT", (await call(x, "PUT", "/api/settings/keep-alive", {"keep_alive": d["keep_alive"]}))[0])
    c, d = await call(x, "GET", "/api/settings/language")
    t.add("idioma GET", c)
    if c == 200 and isinstance(d, dict) and d.get("language"):
        t.add("idioma POST", (await call(x, "POST", "/api/settings/language", {"language": d["language"]}))[0])
    t.add("searxng GET", (await call(x, "GET", "/api/settings/searxng"))[0])
    t.add("web-search-info", (await call(x, "GET", "/api/settings/web-search-info"))[0])
    t.add("uistate PUT", (await call(x, "PUT", f"/api/uistate/{Z}", {"value": "1"}))[0])
    c, d = await call(x, "GET", f"/api/uistate/{Z}")
    t.check("uistate devuelve lo guardado", c == 200 and "1" in _txt(d))
    t.add("uistate DELETE", (await call(x, "DELETE", f"/api/uistate/{Z}"))[0])
    return t


async def chats(x: Ctx) -> Trace:
    t = Trace()
    status, intent = await call(x, "POST", "/api/chat/intent", {"prompt": "Crea una página web HTML"})
    if t.add("chat: intención de archivo", status):
        t.check("chat detecta la solicitud de archivo", isinstance(intent, dict) and intent.get("kind") in ("create_file", "open"))
    cid = f"{Z}-{int(time.time())}"
    t.add("prompt guardado", (c := (await call(x, "POST", "/api/chat/prompts", {"title": Z, "content": "plantilla de prueba", "tags": []})))[0])
    pid = (c[1] or {}).get("id") if isinstance(c[1], dict) else None
    if pid:
        t.add("prompt usar", (await call(x, "POST", f"/api/chat/prompts/{pid}/use"))[0])
        t.add("prompt borrar", (await call(x, "DELETE", f"/api/chat/prompts/{pid}"))[0])
    t.add("chat guardar", (await call(x, "PUT", f"/api/chats/{cid}", {"title": Z, "messages": [{"role": "user", "content": "hola"}]}))[0])
    t.add("chat añadir mensaje", (await call(x, "POST", f"/api/chats/{cid}/messages", {"role": "assistant", "content": "ok"}))[0])
    c, d = await call(x, "GET", f"/api/chats/{cid}")
    t.add("chat leer", c)
    t.check("el chat contiene sus mensajes", c == 200 and "ok" in _txt(d))
    t.add("chat buscar", (await call(x, "GET", "/api/chats/search", params={"q": Z}))[0])
    t.add("chat renombrar", (await call(x, "PATCH", f"/api/chats/{cid}", {"title": Z + "2"}))[0])
    t.add("chat borrar", (await call(x, "DELETE", f"/api/chats/{cid}"))[0])
    t.check("el chat ya no existe", (await call(x, "GET", f"/api/chats/{cid}"))[0] in (404, 410))
    t.add("historial", (await call(x, "GET", "/api/chat/history"))[0])
    t.add("estrategias", (await call(x, "GET", "/api/chat/strategies"))[0])
    return t


async def skills(x: Ctx) -> Trace:
    t = Trace()
    sk = {"id": Z, "name": "Prueba", "description": "skill de prueba", "triggers": Z, "body": "Responde siempre OK."}
    t.add("validar", (await call(x, "POST", "/api/skills/validate", sk))[0], ok=(200, 201, 400, 422))
    c = await call(x, "POST", "/api/skills/user", sk)
    t.add("crear", c[0])
    if c[0] in (200, 201):
        t.add("leer", (await call(x, "GET", f"/api/skills/{Z}"))[0])
        t.add("historial", (await call(x, "GET", f"/api/skills/user/{Z}/history"))[0])
        t.add("coincidencia por palabra", (await call(x, "GET", "/api/skills/match", params={"q": Z}))[0])
        t.add("borrar", (await call(x, "DELETE", f"/api/skills/user/{Z}"))[0])
    t.add("recargar", (await call(x, "POST", "/api/skills/reload"))[0])
    return t


async def memoria_extra(x: Ctx) -> Trace:
    t = Trace()
    for lbl, p in [("estadísticas", "/api/memory/stats"), ("lista", "/api/memory/list"), ("semántica", "/api/memory/semantic"), ("archivos", "/api/memory/files"),
                   ("núcleo", "/api/memory/core"), ("exportar", "/api/memory/export"), ("exportar md", "/api/memory/export-md"), ("registro", "/api/memory/log"),
                   ("inyectada", "/api/memory/injected?conv=zzselftest"), ("pendientes", "/api/memory/pending"), ("prompt de importar", "/api/memory/import-prompt"), ("perfil", "/api/memory/profile")]:
        t.add(lbl, (await call(x, "GET", p))[0])
    c = await call(x, "PUT", "/api/memory/profile/fact", {"key": Z, "text": "dato de perfil de prueba"})
    t.add("perfil: guardar dato", c[0])
    c2 = await call(x, "GET", "/api/memory/profile")
    t.check("perfil: el dato aparece", Z in _txt(c2[1]))
    t.add("perfil: borrar dato", (await call(x, "DELETE", "/api/memory/profile/fact", params={"key": Z}))[0])
    t.check("perfil: el dato se fue", Z not in _txt((await call(x, "GET", "/api/memory/profile"))[1]))
    return t


async def archivos_extra(x: Ctx) -> Trace:
    t = Trace()
    base = f"{Z}x"
    t.add("escribir", (await call(x, "POST", "/api/files/write", {"path": f"{base}/a.txt", "content": "hola", "overwrite": True}))[0])
    t.add("mkdir", (await call(x, "POST", "/api/files/mkdir", {"path": f"{base}/d"}))[0])
    t.add("mover", (await call(x, "POST", "/api/files/move", {"src": f"{base}/a.txt", "dst": f"{base}/d/a.txt", "overwrite": True}))[0])
    t.add("copiar", (await call(x, "POST", "/api/files/copy", {"src": f"{base}/d/a.txt", "dst": f"{base}/d/b.txt", "overwrite": True}))[0])
    c, d = await call(x, "GET", "/api/files/list", params={"path": f"{base}/d"})
    t.add("listar", c)
    t.check("el archivo movido aparece", "a.txt" in _txt(d))
    t.check("la copia aparece", "b.txt" in _txt(d))
    t.add("vista previa", (await call(x, "GET", "/api/files/preview", params={"path": f"{base}/d/a.txt"}))[0], ok=(200, 400, 415))
    t.add("raw", (await call(x, "GET", "/api/files/raw", params={"path": f"{base}/d/a.txt"}))[0])
    t.add("raíz", (await call(x, "GET", "/api/files/root"))[0])
    t.add("puntos de control", (await call(x, "GET", "/api/files/checkpoints"))[0])
    t.add("almacenamiento", (await call(x, "GET", "/api/files/storage"))[0])
    t.add("exportar", (await call(x, "POST", "/api/files/export", {"path": f"{base}/d"}))[0], ok=(200, 201, 400, 404, 405))
    t.add("borrar", (await call(x, "POST", "/api/files/delete", {"path": base, "permanent": True, "confirm": True}))[0])
    return t


async def proyectos(x: Ctx) -> Trace:
    t = Trace()
    b64 = base64.b64encode(b"hola proyecto").decode()
    t.add("subir archivo", (await call(x, "POST", f"/api/projects/{Z}/files", {"files": [{"path": "a.txt", "content_b64": b64}]}))[0])
    c, d = await call(x, "GET", f"/api/projects/{Z}/files")
    t.add("listar archivos", c)
    t.check("el archivo subido aparece", "a.txt" in _txt(d))
    t.add("leer raw", (await call(x, "GET", f"/api/projects/{Z}/files/raw", params={"path": "a.txt"}))[0])
    t.add("memoria del proyecto", (await call(x, "GET", f"/api/projects/{Z}/memory"))[0])
    t.add("ejecuciones", (await call(x, "GET", f"/api/projects/{Z}/runs"))[0])
    t.add("borrar archivo", (await call(x, "DELETE", f"/api/projects/{Z}/files", params={"path": "a.txt"}))[0])
    try:
        from app.memory import projects as pj
        shutil.rmtree(pj.project_root(Z), ignore_errors=True)
    except Exception:                                           # noqa: BLE001
        pass
    return t


async def maestro_fases(x: Ctx) -> Trace:
    """Fases 4–6 del maestro: bloques de memoria, proyectos canónicos, ejecuciones y aprobaciones (sin tocar datos reales)."""
    t = Trace()
    c, d = await call(x, "GET", "/api/memory/blocks")
    t.add("bloques de memoria", c, ok=(200, 503))
    t.check("el índice respeta su tope", not isinstance(d, dict) or d.get("index_tokens", 0) <= d.get("index_max_tokens", 400))
    t.add("editar bloque inexistente → 404", (await call(x, "PUT", f"/api/memory/blocks/{Z}", {"value": "x"}))[0], ok=(404, 503))
    t.add("confirmar bloque inexistente → 404", (await call(x, "POST", f"/api/memory/blocks/{Z}/confirm"))[0], ok=(404, 503))
    t.add("rechazar bloque inexistente → 404", (await call(x, "POST", f"/api/memory/blocks/{Z}/reject"))[0], ok=(404, 503))
    t.add("personalización: valor no válido → 422", (await call(x, "PUT", f"/api/memory/personalization/{Z}", {"enabled": "x"}))[0],
          ok=(422, 503))
    t.add("importar v2: vista previa vacía → 400", (await call(x, "POST", "/api/memory/import-v2/preview", {"text": ""}))[0], ok=(400, 503))
    t.add("importar v2: aplicar vacío → 400", (await call(x, "POST", "/api/memory/import-v2/apply", {"text": "", "approve": []}))[0],
          ok=(400, 503))
    pid = f"{Z}-proj"
    t.add("crear proyecto", (await call(x, "POST", "/api/projects", {"id": pid, "name": "Prueba automática"}))[0], ok=(200, 409))
    c, d = await call(x, "GET", f"/api/projects/{pid}")
    t.add("leer proyecto", c)
    rev = d.get("revision", 1) if isinstance(d, dict) else 1
    t.add("editar con revisión", (await call(x, "PUT", f"/api/projects/{pid}", {"changes": {"name": "Prueba 2"}, "revision": rev}))[0])
    t.add("revisión vieja → 409", (await call(x, "PUT", f"/api/projects/{pid}", {"changes": {"name": "X"}, "revision": rev}))[0], ok=(409,))
    c, d = await call(x, "POST", "/api/projects/import", {"projects": [{"id": pid, "name": "Prueba 2"}]})
    t.add("importar (idempotente)", c)
    t.check("la importación no duplica", isinstance(d, dict) and not d.get("imported"))
    t.add("borrar metadatos", (await call(x, "DELETE", f"/api/projects/{pid}"))[0])
    t.add("ejecuciones", (await call(x, "GET", "/api/runs"))[0])
    t.add("cancelar ejecución inexistente", (await call(x, "POST", f"/api/runs/{Z}/cancel"))[0])
    t.add("aprobar acción con hash falso", (await call(x, "POST", "/api/files/actions/approve", {"hash": Z}))[0], ok=(400, 403, 404, 422))
    return t


async def codigo(x: Ctx) -> Trace:
    t = Trace()
    d = tempfile.mkdtemp(prefix="andromeda-selftest-code-")
    (Path(d) / "hola.py").write_text("print('hola')\n", encoding="utf-8")
    t.add("presets", (await call(x, "GET", "/api/code/presets"))[0])
    c, r = await call(x, "POST", "/api/code/folders", {"path": d})
    if not t.add("registrar carpeta", c):
        shutil.rmtree(d, ignore_errors=True)
        return t
    fid = (r or {}).get("id") or (r or {}).get("folder", {}).get("id") if isinstance(r, dict) else None
    try:
        return await _codigo_carpeta(x, t, d, fid)
    finally:                                               # UI-B: aunque falle a medias, no deja la carpeta registrada ni en disco
        await _limpiar_carpetas(x, [fid] if fid else [])
        shutil.rmtree(d, ignore_errors=True)


async def _codigo_carpeta(x: Ctx, t: Trace, d: str, fid: str | None) -> Trace:
    if fid:
        t.add("git", (await call(x, "GET", f"/api/code/folders/{fid}/git"))[0])
        t.add("puntos de control", (await call(x, "GET", f"/api/code/folders/{fid}/checkpoints"))[0])
        t.add("worktrees (carpeta sin git → 400 válido)", (await call(x, "GET", f"/api/code/folders/{fid}/worktrees"))[0], ok=(200, 400))
        for que, ruta in (("revisión", "review?conv=selftest"), ("ajustes por capas", "settings"), ("agentes", "agents"), ("memoria de la carpeta", "memory")):
            t.add(que, (await call(x, "GET", f"/api/code/folders/{fid}/{ruta}"))[0])
        t.add("equipo de agentes", (await call(x, "GET", "/api/code/agent-settings"))[0])
        t.add("captura que no existe → 404", (await call(x, "GET", "/api/code/page-shots/" + "0" * 32))[0], ok=(404,))
        t.add("mcp de la carpeta", (await call(x, "GET", f"/api/code/folders/{fid}/mcp"))[0])
        c2, o = await call(x, "POST", f"/api/code/folders/{fid}/terminal", {"command": "echo hola-selftest"}, timeout=30)
        t.add("terminal", c2)
        t.check("el terminal ejecuta el comando", "hola-selftest" in _txt(o))
        # PANE-02/04: terminal interactivo (409 = no disponible en este sistema, válido) y archivos de la carpeta
        c3, term = await call(x, "POST", "/api/code/terminals", {"folder": fid, "isolated": True, "cols": 80, "rows": 24}, timeout=30)
        t.add("terminal interactivo (409 = no disponible aquí)", c3, ok=(200, 409))
        tid = term.get("id") if isinstance(term, dict) else None
        t.add("terminales vivas", (await call(x, "GET", "/api/code/terminals", params={"folder": fid}))[0])
        if tid:
            t.add("renombrar terminal", (await call(x, "PATCH", f"/api/code/terminals/{tid}", {"title": "selftest"}))[0])
            t.add("cerrar terminal", (await call(x, "DELETE", f"/api/code/terminals/{tid}", params={"force": "true"}))[0])
        t.add("árbol de archivos", (await call(x, "GET", f"/api/code/folders/{fid}/fs/tree"))[0])
        c4, rd = await call(x, "GET", f"/api/code/folders/{fid}/fs/read", params={"path": "hola.py"})
        t.add("leer archivo", c4)
        if c4 == 200 and isinstance(rd, dict):
            c5, _ = await call(x, "PUT", f"/api/code/folders/{fid}/fs/write", {"path": "hola.py", "content": "print('adios')\n", "base_hash": rd.get("hash", "")})
            t.add("escribir con hash", c5)
        t.add("versiones del archivo", (await call(x, "GET", f"/api/code/folders/{fid}/fs/versions", params={"path": "hola.py"}))[0])
        t.add("buscar en archivos", (await call(x, "GET", f"/api/code/folders/{fid}/fs/search", params={"q": "print", "content": "true"}))[0])
        # UI-B: operaciones del panel Archivos, solo dentro de la carpeta temporal de la Prueba (borrar va a OMITIDAS: usa la papelera)
        t.add("crear carpeta", (await call(x, "POST", f"/api/code/folders/{fid}/fs/mkdir", {"path": Z}))[0])
        t.add("renombrar", (await call(x, "POST", f"/api/code/folders/{fid}/fs/rename", {"path": Z, "to": Z + "2"}))[0])
        t.add("vista previa de imagen (no imagen → 404)", (await call(x, "GET", f"/api/code/folders/{fid}/fs/raw", params={"path": "hola.py"}))[0], ok=(404,))
        t.add("ver un archivo creado", (await call(x, "GET", f"/api/code/folders/{fid}/fs/view/hola.py"))[0])
        await _hilos_y_perfiles(x, t, fid)
        t.add("quitar carpeta", (await call(x, "DELETE", f"/api/code/folders/{fid}"))[0])
    else:
        t.warn.append("no se obtuvo el id de la carpeta registrada")
    # PANE-03: política del visor (sin salir a internet: la comprobación de una URL ya resuelve en local)
    t.add("política del visor", (await call(x, "GET", "/api/browser/policy"))[0])
    t.add("comprobar URL del visor", (await call(x, "POST", "/api/browser/check", {"url": "http://169.254.169.254/"}))[0])
    t.add("aprobar servidor local", (await call(x, "POST", "/api/browser/approve", {"url": "http://127.0.0.1:9/"}))[0])
    t.add("revocar servidor local", (await call(x, "DELETE", "/api/browser/approve", {"url": "http://127.0.0.1:9/"}))[0])
    shutil.rmtree(d, ignore_errors=True)
    return t


async def _hilos_y_perfiles(x: Ctx, t: Trace, fid: str) -> None:
    """Hilos de Code y perfiles de entorno (15-dic). Sin crear un hilo real (arrancaría el LLM): validación y 404 son respuestas válidas."""
    t.add("hilos de la carpeta", (await call(x, "GET", "/api/code/threads", params={"folder": fid}))[0])
    t.add("crear hilo sin tarea (400 válido)", (await call(x, "POST", "/api/code/threads", {"folder_id": fid, "task": ""}))[0], ok=(400,))
    t.add("hilo inexistente", (await call(x, "GET", f"/api/code/threads/{Z}"))[0], ok=(404,))
    for path, body in (("message", {"text": "hola"}), ("decision", {"message_id": 1, "choice": 0}), ("rename", {"title": "x"}),
                       ("resolve", {"resolved": True}), ("reminder", {"days": 1}), ("stop", {}), ("seen", {})):
        t.add(f"hilo inexistente: {path}", (await call(x, "POST", f"/api/code/threads/{Z}/{path}", body))[0], ok=(404,))
    base = f"/api/code/env-profiles/{fid}/selftest"
    t.add("perfil de entorno: guardar", (await call(x, "PUT", base, {"runtime": "local", "network": "off", "vars": {"SELFTEST": "1"}, "setup": ["echo hola"]}))[0])
    t.add("perfiles de entorno", (await call(x, "GET", "/api/code/env-profiles", params={"folder": fid}))[0])
    t.add("perfil por defecto", (await call(x, "POST", f"{base}/default"))[0])
    t.add("preparar sin confirmar (428 válido)", (await call(x, "POST", f"{base}/setup", {}))[0], ok=(428,))
    t.add("perfil de entorno: borrar", (await call(x, "DELETE", base))[0])


async def agente_extra(x: Ctx) -> Trace:
    t = Trace()
    for lbl, p in [("herramientas", "/api/agent/tools"), ("hooks", "/api/agent/hooks"), ("instrucciones", "/api/agent/instructions"), ("prompt inicial", "/api/agent/init-prompt"),
                   ("contexto", "/api/agent/context"), ("sandbox", "/api/agent/sandbox"), ("sesión", "/api/agent/session")]:
        t.add(lbl, (await call(x, "GET", p))[0])
    t.add("evaluar tarea", (await call(x, "POST", "/api/agent/assess", {"task": "crear un archivo"}))[0], ok=(200, 201, 400, 422))
    return t


async def alertas_ab(x: Ctx) -> Trace:
    t = Trace()
    c, d = await call(x, "GET", "/api/alerts/config")
    t.add("alertas: config", c)
    if c == 200 and isinstance(d, dict):
        t.add("alertas: guardar (mismo valor)", (await call(x, "PUT", "/api/alerts/config", d))[0])
    t.add("alertas: comprobar", (await call(x, "POST", "/api/alerts/check"))[0])
    c = await call(x, "POST", "/api/ab", {"id": Z, "variants": [{"name": "a"}, {"name": "b"}], "active": False})
    t.add("A/B: crear", c[0], ok=(200, 201, 400, 422))
    if c[0] in (200, 201):
        t.add("A/B: resultados", (await call(x, "GET", f"/api/ab/{Z}/results"))[0])
        t.add("A/B: borrar", (await call(x, "DELETE", f"/api/ab/{Z}"))[0])
    t.add("A/B: lista", (await call(x, "GET", "/api/ab"))[0])
    return t


async def documentos(x: Ctx) -> Trace:
    t = Trace()
    for fmt in ("md", "docx", "pdf", "xlsx"):
        t0 = time.perf_counter()
        r = await x.c.post("/api/documents/generate", json={"content": "# Título\n\nTexto de prueba.\n\n- uno\n- dos", "format": fmt, "title": Z}, timeout=60)
        ms = round((time.perf_counter() - t0) * 1000)
        t.add(f"{fmt} ({ms} ms, {len(r.content)} B)", r.status_code)
        t.check(f"{fmt} no vacío", len(r.content) > 10)
        t.data[f"{fmt}_ms"] = ms
    return t


async def varios(x: Ctx) -> Trace:
    t = Trace()
    t.add("compartir: vista previa", (await call(x, "POST", "/api/share/preview", {"files": [], "cut": 0}))[0], ok=(200, 201, 400, 422))
    t.add("soporte: vista previa", (await call(x, "GET", "/api/support/preview"))[0])
    t.add("política: vista previa", (await call(x, "POST", "/api/policy/preview", {}))[0], ok=(200, 201, 400, 422))
    t.add("entrenamiento: estado", (await call(x, "GET", "/api/training"))[0])
    t.add("edición", (await call(x, "GET", "/api/edition"))[0])
    t.add("registro de modelos", (await call(x, "GET", "/api/registry"))[0])
    t.add("tareas programadas", (await call(x, "GET", "/api/schedules"))[0])
    t.add("backups", (await call(x, "GET", "/api/backup/list"))[0])
    t.add("red: estado", (await call(x, "GET", "/api/network/status"))[0])
    t.add("seguridad", (await call(x, "GET", "/api/security/overview"))[0])
    t.add("voz: estado", (await call(x, "GET", "/api/voice/status"))[0])
    t.add("imágenes: estado", (await call(x, "GET", "/api/image-jobs/status"))[0])
    t.add("visión: modelos", (await call(x, "GET", "/api/vision/models"))[0])
    return t


async def proveedores(x: Ctx) -> Trace:
    t = Trace()
    t0 = time.perf_counter()
    c, d = await call(x, "POST", "/api/search/test", {"providers": ["wikipedia"]}, timeout=40)
    t.add(f"buscar (wikipedia, {round((time.perf_counter() - t0) * 1000)} ms)", c, ok=(200, 403))
    t.data["resultado"] = _txt(d)[:300]
    c2, d2 = await call(x, "POST", "/api/system/external-test", {}, timeout=40)
    t.add("prueba de red externa", c2, ok=(200, 403, 404))
    return t


async def ia_asistentes(x: Ctx) -> Trace:
    """Funciones de IA que solo se llaman con modelo: aquí se prueba el contrato con entradas vacías/ficticias (sin gastar LLM)."""
    t = Trace()
    t.add("ADR: plantillas", (await call(x, "POST", "/api/adr/list-templates"))[0])
    t.add("sandbox: análisis estático", (await call(x, "POST", "/api/sandbox/check", {"code": "import os\nos.system('ls')", "language": "python"}))[0])
    t.add("feedback: enviar", (await call(x, "POST", "/api/feedback", {"positive": True, "request_id": Z, "comment": Z}))[0])
    t.add("feedback: estadísticas", (await call(x, "GET", "/api/feedback"))[0])
    t.add("contexto: indexar carpeta inexistente → 404", (await call(x, "POST", "/api/context/index", {"path": "/zzselftest-no-existe"}))[0], ok=(404, 400))
    t.add("contexto: preguntar sin índice", (await call(x, "POST", "/api/context/query", {"question": "hola"}))[0], ok=(200, 400, 404, 409, 503))
    t.add("investigar: cancelar inexistente → 4xx", (await call(x, "POST", f"/api/research/{Z}/cancel"))[0], ok=(404, 400))
    t.add("investigar: reanudar inexistente → 404", (await call(x, "POST", f"/api/research/{Z}/resume"))[0], ok=(404, 400))
    t.add("investigar: recientes", (await call(x, "GET", "/api/research/recent"))[0])
    for ruta in ("", "/events"):
        t.add(f"investigar{ruta}: inexistente → 4xx", (await call(x, "GET", f"/api/research/{Z}{ruta}"))[0], ok=(404, 400))
    for ruta in ("/steer", "/document"):
        t.add(f"investigar{ruta}: inexistente → 4xx", (await call(x, "POST", f"/api/research/{Z}{ruta}", {"text": "x"}))[0], ok=(404, 400))
    t.add("investigar: borrar inexistente → 4xx", (await call(x, "DELETE", f"/api/research/{Z}"))[0], ok=(404, 400))
    t.add("mejorar prompt (vacío → 4xx)", (await call(x, "POST", "/api/improve", {"prompt": ""}))[0], ok=(400, 422, 503))
    t.add("sugerir (vacío → 4xx)", (await call(x, "POST", "/api/suggest", {"user": "", "assistant": ""}))[0], ok=(200, 400, 422, 503))
    t.add("resumen (vacío → 4xx)", (await call(x, "POST", "/api/overview", {"text": ""}))[0], ok=(200, 400, 422, 503))
    t.add("evaluar respuesta (vacío)", (await call(x, "POST", "/api/chat/evaluate", {}))[0], ok=(200, 400, 404, 422, 503))
    t.add("agente: compactar sin mensajes", (await call(x, "POST", "/api/agent/compact", {"messages": [], "conv_id": Z}))[0], ok=(200, 400, 422, 503))
    return t


async def memoria_flujos(x: Ctx) -> Trace:
    t = Trace()
    c0, md = await call(x, "GET", "/api/memory/export-md")
    t.add("importar: vista previa (con el propio export)", (await call(x, "POST", "/api/memory/import-md/preview", {"text": md if isinstance(md, str) else ""}))[0], ok=(200, 400))
    t.add("importar: texto plano (sin datos)", (await call(x, "POST", "/api/memory/import", {"text": ""}))[0], ok=(200, 400))
    t.add("importar: aplicar sin ids", (await call(x, "POST", "/api/memory/import-md/apply", {"text": "", "ids": []}))[0], ok=(200, 400))
    t.add("núcleo: guardar (mismo valor)", (await call(x, "PUT", "/api/memory/core", {"keys": (await call(x, "GET", "/api/memory/core"))[1].get("keys", []) if isinstance((await call(x, "GET", "/api/memory/core"))[1], dict) else []}))[0])
    t.add("inyectada: excluir/incluir", (await call(x, "POST", "/api/memory/injected/exclude", {"conv": Z, "item": f"core:{Z}", "on": True}))[0])
    await call(x, "POST", "/api/memory/injected/exclude", {"conv": Z, "item": f"core:{Z}", "on": False})
    t.add("deshacer registro inexistente", (await call(x, "POST", "/api/memory/log/999999999/undo"))[0], ok=(200, 404))
    t.add("pendiente: aprobar inexistente", (await call(x, "POST", f"/api/memory/pending/{Z}/approve"))[0], ok=(200, 404))
    t.add("pendiente: rechazar inexistente", (await call(x, "DELETE", f"/api/memory/pending/{Z}"))[0], ok=(200, 404))
    t.add("perfil: borrar tema inexistente", (await call(x, "DELETE", f"/api/memory/profile/fact/{Z}"))[0], ok=(200, 404))
    t.add("purgar sensibles (simulación)", (await call(x, "POST", "/api/memory/purge-sensitive", {"dry_run": True}))[0])
    t.add("memoria del proyecto", (await call(x, "PUT", f"/api/projects/{Z}/memory", {"text": "nota de prueba"}))[0], ok=(200, 400, 404))
    try:
        from app.memory import projects as pj
        shutil.rmtree(pj.project_root(Z), ignore_errors=True)
    except Exception:                                           # noqa: BLE001
        pass
    return t


async def skills_flujos(x: Ctx) -> Trace:
    t = Trace()
    t.add("lista de errores", (await call(x, "GET", "/api/skills/errors"))[0])
    t.add("coincidencia", (await call(x, "GET", "/api/skills/match", params={"q": "docker"}))[0])
    t.add("sugerir", (await call(x, "POST", "/api/skills/suggest", {"conv": Z, "text": "quiero hacer un informe en pdf", "file_types": ["pdf"]}))[0])
    t.add("descartar sugerencia", (await call(x, "POST", "/api/skills/suggest/dismiss", {"id": Z, "conv": Z}))[0])
    t.add("borrador desde conversación vacía", (await call(x, "POST", "/api/skills/draft", {"conv": Z, "name": Z}))[0], ok=(200, 400, 404))
    t.add("validar borrador", (await call(x, "POST", "/api/skills/draft/check", {"name": Z, "description": "prueba", "body": "Responde OK."}))[0])
    t.add("guardar desde conversación sin aprobar", (await call(x, "POST", "/api/skills/from-conversation", {"name": Z, "description": "x", "body": "x", "approved": False}))[0], ok=(200, 400, 403, 409))
    t.add("importar vacío", (await call(x, "POST", "/api/skills/import", {}))[0], ok=(200, 400, 422))
    sk = {"id": Z, "name": Z, "description": "skill de prueba", "triggers": Z, "body": "Responde siempre OK."}
    if t.add("crear (v1)", (await call(x, "POST", "/api/skills/user", sk))[0], ok=(200, 201)):
        await call(x, "POST", "/api/skills/user", {**sk, "body": "Responde siempre OK (v2)."})
        t.add("restaurar versión inexistente", (await call(x, "POST", f"/api/skills/user/{Z}/restore", {"version": "0"}))[0], ok=(200, 400, 404))
        t.add("exportar", (await call(x, "GET", f"/api/skills/{Z}/export"))[0], ok=(200, 404))
        t.add("borrar", (await call(x, "DELETE", f"/api/skills/user/{Z}"))[0])
    return t


async def tareas_y_registro(x: Ctx) -> Trace:
    t = Trace()
    c, d = await call(x, "POST", "/api/schedules", {"title": Z, "prompt": "di OK", "kind": "daily", "at": "03:33", "enabled": False, "tools": "none"})
    if t.add("tarea: crear (desactivada)", c, ok=(200, 201)) and isinstance(d, dict) and d.get("id"):
        sid = d["id"]
        t.add("tarea: editar", (await call(x, "PATCH", f"/api/schedules/{sid}", {"title": Z + "2"}))[0])
        t.add("tarea: borrar", (await call(x, "DELETE", f"/api/schedules/{sid}"))[0])
        t.check("tarea: ya no existe", Z not in _txt((await call(x, "GET", "/api/schedules"))[1]))
    c, d = await call(x, "POST", "/api/registry", {"model": Z, "version": "0", "eval_score": 1, "notes": Z})
    if t.add("registro: crear versión", c, ok=(200, 201)) and isinstance(d, dict):
        vid = d.get("id") or (d.get("version") or {}).get("id") if isinstance(d.get("version"), dict) else d.get("id")
        if vid:
            t.add("registro: promover", (await call(x, "POST", f"/api/registry/{vid}/promote", {"stage": "staging"}))[0], ok=(200, 400))
            t.add("registro: borrar", (await call(x, "DELETE", f"/api/registry/{vid}"))[0])
        else:
            t.warn.append("registro: no se obtuvo id")
    t.add("métricas: importar informe inválido → 4xx", (await call(x, "POST", "/api/metrics/eval/import", {"report": {}, "label": Z}))[0], ok=(200, 422, 400))
    for fmt in ("pdf", "docx", "xlsx"):
        t.add(f"métricas: informe {fmt}", (await call(x, "POST", "/api/metrics/report", {"range": "24h", "format": fmt}))[0])
    t.add("métricas: borrar inexistente", (await call(x, "DELETE", "/api/metrics/eval/999999"))[0], ok=(200, 404))
    return t


async def ajustes_flujos(x: Ctx) -> Trace:
    """Cada ajuste se lee y se reescribe con su mismo valor: así se prueba el guardado sin cambiar nada."""
    t = Trace()
    c, d = await call(x, "GET", "/api/search/settings")
    t.add("búsqueda: ajustes GET", c)
    if c == 200 and isinstance(d, dict):
        t.add("búsqueda: ajustes PUT (mismos)", (await call(x, "PUT", "/api/search/settings", {k: v for k, v in d.items() if k in ("providers", "searxng_url")}))[0], ok=(200, 400))
    c0, d0 = await call(x, "GET", "/api/settings/searxng")
    t.add("SearXNG: guardar (la misma URL)", (await call(x, "PUT", "/api/settings/searxng", {"url": (d0.get("url") if isinstance(d0, dict) else "") or ""}, timeout=30))[0], ok=(200, 400))
    t.add("SearXNG: URL inválida → 400", (await call(x, "PUT", "/api/settings/searxng", {"url": "ftp://x"}))[0], ok=(400,))
    c, d = await call(x, "GET", "/api/diagnostics")
    if t.add("diagnóstico: estado", c) and isinstance(d, dict) and "enabled" in d:
        t.add("diagnóstico: PUT (mismo)", (await call(x, "PUT", "/api/diagnostics", {"enabled": d["enabled"]}))[0])
    t.add("diagnóstico: eventos del cliente", (await call(x, "POST", "/api/diagnostics/client", {"events": [{"category": "prueba", "event": "zzselftest cliente", "level": "info"}]}))[0], ok=(200, 204, 400))
    c, d = await call(x, "GET", "/api/training")
    if t.add("entrenamiento: estado", c) and isinstance(d, dict) and "enabled" in d:
        t.add("entrenamiento: PUT (mismo)", (await call(x, "PUT", "/api/training", {"enabled": d["enabled"]}))[0])
    t.add("política: leer", (c2 := await call(x, "GET", "/api/policy"))[0])
    if isinstance(c2[1], dict) and "policy" in c2[1]:
        t.add("política: guardar (misma)", (await call(x, "PUT", "/api/policy", {"policy": c2[1]["policy"]}))[0], ok=(200, 400))
    t.add("carpeta de trabajo: leer", (c3 := await call(x, "GET", "/api/files/root"))[0])
    t.add("red externa: puerto inválido → 400", (await call(x, "POST", "/api/system/external-test", {"port": 1}))[0], ok=(400,))
    t.add("modelo de embeddings: desconocido → 400", (await call(x, "PUT", "/api/models/embeddings/active", {"model": "zzselftest"}))[0], ok=(400,))
    t.add("modelo: probar especialista inexistente → 404", (await call(x, "POST", f"/api/models/{Z}/test"))[0], ok=(404, 400))
    t.add("rol: asignar sin tema → 400", (await call(x, "PUT", f"/api/models/role/{Z}", {"topic": "", "instructions": ""}))[0], ok=(400,))
    t.add("rol: asignar y quitar", (await call(x, "PUT", f"/api/models/role/{Z}", {"topic": Z, "instructions": Z}))[0], ok=(200, 400, 404))
    t.add("rol: quitar", (await call(x, "DELETE", f"/api/models/role/{Z}"))[0], ok=(200, 404))
    t.add("MCP: recargar", (await call(x, "POST", "/api/mcp/reload", timeout=90))[0], ok=(200, 503))
    # 07-nov: conectores CLI (solo lectura), plugins y presupuesto de caché KV por modelo
    c, d = await call(x, "GET", "/api/mcp/cli")
    t.add("CLI: perfiles (ejecución desactivada)", c, ok=(200,))
    c, d = await call(x, "GET", "/api/plugins")
    if t.add("plugins: catálogo", c) and isinstance(d, dict) and d.get("plugins"):
        p = d["plugins"][0]
        t.add("plugins: guardar el mismo estado", (await call(x, "POST", f"/api/plugins/{p['id']}",
              {"enabled": p.get("enabled"), "modes": p.get("active_modes")}))[0], ok=(200,))
    t.add("plugins: directorio de terceros", (await call(x, "GET", "/api/plugins/directory"))[0], ok=(200,))
    t.add("plugins: ficha", (await call(x, "GET", "/api/plugins/small-business"))[0], ok=(200, 404))
    t.add("plugins: archivo de la ficha", (await call(x, "GET", "/api/plugins/small-business/file?path=README.md"))[0], ok=(200, 404))
    t.add("conectores: directorio", (await call(x, "GET", "/api/mcp/directory"))[0], ok=(200,))
    t.add("CLI: prueba del sandbox", (await call(x, "GET", "/api/mcp/cli/selftest", timeout=60))[0], ok=(200,))
    t.add("plugins: inexistente → 404", (await call(x, "POST", f"/api/plugins/{Z}", {"enabled": True}))[0], ok=(404,))
    c, d = await call(x, "GET", "/api/models")
    _m = ""
    if isinstance(d, dict):
        _m = next((s.get("model_name") or s.get("model") for s in (d.get("specialists") or d.get("models") or []) if isinstance(s, dict)), "") or ""
    t.add("caché KV por modelo", (await call(x, "GET", f"/api/models/kv?model={_m or Z}", timeout=30))[0], ok=(200,))
    return t


async def agente_flujos(x: Ctx) -> Trace:
    t = Trace()
    t.add("trabajo inexistente: cancelar", (await call(x, "POST", f"/api/agent/jobs/{Z}/cancel"))[0], ok=(200, 404))
    t.add("trabajo inexistente: aprobar", (await call(x, "POST", f"/api/agent/jobs/{Z}/approve", {"id": Z, "allow": False}))[0], ok=(200, 404))
    t.add("trabajo inexistente: pregunta lateral", (await call(x, "POST", f"/api/agent/jobs/{Z}/aside", {"question": "hola"}))[0], ok=(200, 404))
    t.add("resumen sin guardar: editar → 404", (await call(x, "PUT", f"/api/agent/summary/{Z}", {"summary": "resumen de prueba"}))[0], ok=(404,))
    t.add("resumen: leer", (await call(x, "GET", f"/api/agent/summary/{Z}"))[0])
    t.add("resumen: borrar", (await call(x, "DELETE", f"/api/agent/summary/{Z}"))[0])
    t.add("fiabilidad: borrar modelo ficticio", (await call(x, "DELETE", "/api/agent/reliability", params={"model": Z}))[0], ok=(200, 404))
    t.add("sesión: eventos", (await call(x, "GET", f"/api/session/{Z}/events"))[0], ok=(200, 404))
    t.add("sesión: descartar ejecución inexistente", (await call(x, "POST", f"/api/session/{Z}/runs/{Z}/discard"))[0], ok=(200, 404))
    t.add("sesión: reanudar ejecución inexistente", (await call(x, "POST", f"/api/session/{Z}/runs/{Z}/resume"))[0], ok=(200, 404, 409))
    c, d = await call(x, "GET", "/api/agent/hooks")
    if c == 200 and isinstance(d, dict) and "hooks" in d:
        t.add("hooks: guardar (mismos)", (await call(x, "PUT", "/api/agent/hooks", {"hooks": d["hooks"]}))[0], ok=(200, 400))
    t.add("A/B: activar/desactivar", (await call(x, "POST", f"/api/ab/{Z}/active", {"active": False}))[0], ok=(200,))
    t.add("imágenes: cancelar trabajo inexistente", (await call(x, "POST", f"/api/image-jobs/jobs/{Z}/cancel"))[0], ok=(200, 404))
    t.add("voz: cancelar descarga (sin descarga)", (await call(x, "POST", "/api/voice/model/cancel"))[0], ok=(200, 404, 409))
    t.add("voz: cancelar TTS (sin descarga)", (await call(x, "POST", "/api/voice/tts/cancel"))[0], ok=(200, 404, 409))
    return t


async def chats_extra(x: Ctx) -> Trace:
    t = Trace()
    t.add("buscar en chats", (await call(x, "GET", "/api/chats/search", params={"q": Z}))[0])
    t.add("importar chats (simulación vacía)", (await call(x, "POST", "/api/chats/import", {"file_base64": ""}, params={"dry_run": "true"}))[0], ok=(200, 400, 422))
    return t


async def sueltos(x: Ctx) -> Trace:
    t = Trace()
    t.add("copia: inspeccionar inexistente", (await call(x, "POST", "/api/backup/inspect", {"name": f"{Z}.zip"}))[0], ok=(400, 404))
    c, d = await call(x, "GET", "/api/files/checkpoints")
    t.add("puntos de control: listar", c)
    cps = (d.get("checkpoints") if isinstance(d, dict) else d) or []
    if cps and isinstance(cps, list) and isinstance(cps[0], dict) and isinstance(cps[0].get("id"), int):
        t.add("punto de control: fijar (mismo estado)", (await call(x, "POST", f"/api/files/checkpoints/{cps[0]['id']}/pin", {"pinned": bool(cps[0].get("pinned", False))}))[0])
    else:
        t.parts.append("sin puntos de control que fijar")
    c, d = await call(x, "GET", "/api/memory/profile")
    if t.add("perfil: leer", c) and isinstance(d, dict) and isinstance(d.get("manual"), str):
        t.add("perfil: guardar texto manual (el mismo)", (await call(x, "PUT", "/api/memory/profile", {"text": d["manual"]}))[0])
    t.add("chats: buscar", (await call(x, "GET", "/api/chats/search", params={"q": Z}))[0])
    return t


async def git_y_mcp(x: Ctx) -> Trace:
    """Carpeta de código con repo git temporal: worktrees, MCP por carpeta.
    UI-B: limpia TODO lo que crea (worktree en disco y su registro incluidos) aunque falle a medias, y nunca toca la carpeta activa
    del usuario (esa vive en la interfaz; aquí solo se registran y quitan carpetas propias)."""
    from app.workspace import git

    t = Trace()
    repo = Path(tempfile.mkdtemp(prefix="andromeda-selftest-git-"))
    wt = repo.with_name(f"{repo.name}-wt-{Z}")  # git crea el worktree junto al repositorio
    creadas: list[str] = []
    try:
        try:
            await asyncio.to_thread(git.run, repo, ["init"], 30)
        except git.GitError as exc:
            raise Skip("git no está disponible") from exc
        (repo / "a.txt").write_text("hola\n", encoding="utf-8")
        await asyncio.to_thread(git.run, repo, ["add", "."], 30)
        await asyncio.to_thread(
            git.run, repo,
            ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-m", "init"], 30,
        )
        c, r = await call(x, "POST", "/api/code/folders", {"path": str(repo)})
        fid = (r or {}).get("id") or ((r or {}).get("folder") or {}).get("id") if isinstance(r, dict) else None
        if not t.add("registrar carpeta git", c) or not fid:
            return t
        creadas.append(fid)
        t.add("worktrees: listar", (await call(x, "GET", f"/api/code/folders/{fid}/worktrees"))[0])
        c, w = await call(x, "POST", f"/api/code/folders/{fid}/worktrees", {"name": Z, "base": "HEAD"})
        t.add("worktree: crear", c, ok=(200, 201, 400, 409))
        wid = (w or {}).get("id") if isinstance(w, dict) else None
        if c in (200, 201) and wid:
            creadas.append(wid)
            # el id es el del WORKTREE (antes se pasaba el del padre → 400 aceptado y el registro quedaba huérfano)
            cq, _ = await call(x, "DELETE", f"/api/code/folders/{wid}/worktree", {"force": True})
            if t.add("worktree: quitar", cq):
                creadas.remove(wid)
        t.add("mcp carpeta: leer", (await call(x, "GET", f"/api/code/folders/{fid}/mcp"))[0])
        t.add("mcp carpeta: guardar vacío", (await call(x, "PUT", f"/api/code/folders/{fid}/mcp", {"servers": {}}))[0], ok=(200, 400, 422))
        t.add("mcp carpeta: aprobar inexistente", (await call(x, "POST", f"/api/code/folders/{fid}/mcp/approve", {"server": Z, "tool": Z}))[0], ok=(200, 400, 404))
        t.add("mcp carpeta: borrar", (await call(x, "DELETE", f"/api/code/folders/{fid}/mcp"))[0], ok=(200, 404))
        if t.add("quitar carpeta", (await call(x, "DELETE", f"/api/code/folders/{fid}"))[0]):
            creadas.remove(fid)
    finally:
        await _limpiar_carpetas(x, creadas)
        # Ambos directorios son temporales y propios de este escenario.
        await asyncio.to_thread(shutil.rmtree, wt, ignore_errors=True)
        await asyncio.to_thread(shutil.rmtree, repo, ignore_errors=True)
    return t


async def _limpiar_carpetas(x: Ctx, ids: list[str]) -> None:
    """Red de seguridad: quita los registros que el escenario no llegó a quitar (y los de autopruebas anteriores)."""
    for fid in ids:
        try:
            await call(x, "DELETE", f"/api/code/folders/{fid}")
        except Exception:                                  # noqa: BLE001 — limpieza: nunca rompe la Prueba
            pass
    try:
        await call(x, "POST", "/api/code/folders/prune")
    except Exception:                                      # noqa: BLE001
        pass


async def ia_con_modelo(x: Ctx) -> Trace:
    """Funciones auxiliares que sí llaman al LLM (solo en la prueba completa y con Ollama)."""
    if not x.ollama_ok or not x.llms:
        raise Skip("sin LLM")
    m = x.active or x.llms[0]["name"]
    t = Trace()
    tt = time.perf_counter()
    c, d = await call(x, "POST", "/api/improve", {"prompt": "dime como hacer un cafe", "model": m}, timeout=180)
    t.add(f"mejorar prompt ({round((time.perf_counter() - tt) * 1000)} ms)", c)
    t.check("mejorar prompt devuelve texto", bool(_txt(d).strip()) and c == 200)
    c, d = await call(x, "POST", "/api/overview", {"text": "Docker es una plataforma que permite empaquetar aplicaciones en contenedores aislados y portables.", "model": m, "style": "short"}, timeout=180)
    t.add("resumen", c, ok=(200, 400, 422))
    c, d = await call(x, "POST", "/api/suggest", {"user": "¿Qué es Docker?", "assistant": "Docker empaqueta aplicaciones en contenedores.", "model": m}, timeout=180)
    t.add("sugerencias de seguimiento", c, ok=(200, 400, 422))
    c, d = await call(x, "POST", "/api/adr/generate", {"decision": "Usar SQLite", "context": "app local", "options": ["SQLite", "Postgres"], "chosen": "SQLite", "project": Z}, timeout=240)
    t.add("ADR: generar", c, ok=(200, 400, 503))
    return t


# (grupo, nombre, función, solo_completa)

async def maestro_v12(x: Ctx) -> Trace:
    """Maestro v1.2 (lote P y entornos): solo lecturas y cálculos sin efectos (compilar/probar una regla, clasificar)."""
    t = Trace()
    t.add("procesos en segundo plano", (await call(x, "GET", "/api/code/background"))[0])
    t.add("proceso inexistente", (await call(x, "GET", "/api/code/background/no-existe"))[0], ok=(404,))
    t.add("entornos", (await call(x, "GET", "/api/code/environments", timeout=30))[0])
    t.add("pantalla de entorno inexistente", (await call(x, "GET", "/api/code/environments/no-existe/screen"))[0], ok=(404, 422))
    t.add("reglas", (await call(x, "GET", "/api/rules"))[0])
    t.add("reglas: compilar", (await call(x, "POST", "/api/rules/compile", {"text": "nunca borrar archivos sin preguntarme"}))[0], ok=(200, 422))
    t.add("reglas: probar", (await call(x, "POST", "/api/rules/test", {"tool": "delete_file", "args": {}}))[0], ok=(200, 422))
    t.add("compromisos", (await call(x, "GET", "/api/commitments"))[0])
    paths = x.run.app.openapi()["paths"]
    for label, path, url, expected in (
        ("correo", "/api/mail", "/api/mail", (200,)),
        ("correo: registro", "/api/mail/audit", "/api/mail/audit", (200,)),
        ("correo: cuenta inexistente", "/api/mail/accounts/{aid}/messages",
         "/api/mail/accounts/no-existe/messages", (404,)),
        ("telegram", "/api/channels/telegram", "/api/channels/telegram", (200,)),
        ("navegador: cesión", "/api/browser/handoff", "/api/browser/handoff", (200,)),
        ("navegador: delegado", "/api/browser/delegated", "/api/browser/delegated", (200,)),
    ):
        if "get" in paths.get(path, {}):
            t.add(label, (await call(x, "GET", url))[0], ok=expected)
    t.add("siguiente paso", (await call(x, "GET", "/api/next-step", params={"conv": "selftest"}))[0])   # NEW-02
    t.add("ACP: política", (await call(x, "POST", "/api/agent/acp/check", {"tool": "write_file", "args": {"path": "x.txt"}}))[0])  # NEW-59
    t.add("compromisos: clasificar", (await call(x, "POST", "/api/commitments/classify", {"tool": "send_email", "args": {}}))[0], ok=(200, 422))
    t.add("claves de confianza", (await call(x, "GET", "/api/skills/trust/keys"))[0])
    t.add("búsqueda unificada", (await call(x, "GET", "/api/customize/search", params={"q": "pdf"}))[0])
    t.add("aislamiento", (await call(x, "GET", "/api/mcp/isolation"))[0])
    t.add("MCP: tareas remotas", (await call(x, "GET", "/api/mcp/tasks"))[0])                  # NEW-03
    t.add("MCP: tarea inexistente", (await call(x, "GET", "/api/mcp/tasks/no-existe"))[0], ok=(404, 503))
    t.add("MCP: resultado inexistente", (await call(x, "GET", "/api/mcp/tasks/no-existe/result"))[0], ok=(404, 503))
    t.add("MCP: interfaces", (await call(x, "GET", "/api/mcp/apps"))[0])                         # NEW-05
    t.add("MCP: interfaz cerrada", (await call(x, "GET", "/api/mcp/apps/no-existe/frame"))[0], ok=(404,))
    t.add("catálogo MCP: fuentes", (await call(x, "GET", "/api/mcp/catalog/sources"))[0])
    t.add("catálogo MCP", (await call(x, "GET", "/api/mcp/catalog"))[0])
    t.add("catálogo MCP: actualizaciones", (await call(x, "GET", "/api/mcp/catalog/updates"))[0])
    t.add("potencia: pack", (await call(x, "GET", "/api/power/pack"))[0])
    t.add("potencia: niveles", (await call(x, "GET", "/api/power/levels/generalist"))[0], ok=(200, 404))
    t.add("memoria: línea temporal", (await call(x, "GET", "/api/memory/timeline"))[0], ok=(200, 422))
    t.add("memoria: exportar v2 (vista previa)", (await call(x, "GET", "/api/memory/export-v2/preview"))[0])
    t.add("RAG: documentos", (await call(x, "GET", "/api/rag/documents"))[0])
    t.add("RAG: estadísticas", (await call(x, "GET", "/api/rag/stats"))[0])
    t.add("RAG: consulta", (await call(x, "GET", "/api/rag/query", params={"q": "prueba"}))[0], ok=(200, 422))
    t.add("aprender skills", (await call(x, "GET", "/api/skill-learning"))[0])                      # NEW-01/20/26/63
    t.add("sesión de aprendizaje inexistente", (await call(x, "GET", "/api/skill-learning/sessions/no-existe"))[0], ok=(404,))
    t.add("workflows", (await call(x, "GET", "/api/workflows"))[0])                                   # NEW-25/28/52
    t.add("workflows: ahorro", (await call(x, "GET", "/api/workflows/savings"))[0])
    t.add("workflow inexistente", (await call(x, "GET", "/api/workflows/no-existe"))[0], ok=(404,))
    _wf = {"format": "andromeda-workflow/1", "id": "selftest", "name": "selftest", "steps": [{"id": "a", "type": "tool", "tool": "list_dir", "args": {}}]}
    t.add("workflows: comprobar", (await call(x, "POST", "/api/workflows/check", {"definition": _wf}))[0])
    t.add("workflows: simular", (await call(x, "POST", "/api/workflows/simulate", {"definition": _wf, "inputs": {}}))[0])
    t.add("aprendizaje en git", (await call(x, "GET", "/api/learning/user"))[0])                      # NEW-27
    t.add("aprendizaje: archivo", (await call(x, "GET", "/api/learning/user/file", params={"path": "README.md"}))[0], ok=(200, 404))
    t.add("revisión de memoria", (await call(x, "GET", "/api/memory-review"))[0])                     # lote P5a
    t.add("clientes MCP de memoria: auditoría", (await call(x, "GET", "/api/memory-mcp/audit"))[0])
    t.add("siembras de memoria", (await call(x, "GET", "/api/memory-seed"))[0])
    t.add("wiki: páginas", (await call(x, "GET", "/api/wiki/pages"))[0])
    t.add("wiki: buscar", (await call(x, "GET", "/api/wiki/search", params={"q": "prueba"}))[0])
    t.add("wiki: fuente inexistente", (await call(x, "GET", "/api/wiki/pages/no-existe/sources/1"))[0], ok=(404,))
    t.add("perfil inexistente", (await call(x, "GET", "/api/personas/no-existe"))[0], ok=(404,))
    t.add("aprendizaje: diff inexistente", (await call(x, "GET", "/api/learning/user/runs/no-existe/diff"))[0], ok=(200, 404, 409))
    t.add("salas: plantillas", (await call(x, "GET", "/api/rooms/templates"))[0])                       # NEW-39
    t.add("sala inexistente", (await call(x, "GET", "/api/rooms/room-no-existe"))[0], ok=(404,))
    t.add("visión: mediciones", (await call(x, "GET", "/api/vision/profile"))[0])                      # NEW-13
    t.add("análisis", (await call(x, "GET", "/api/analyses"))[0])                                     # NEW-51
    t.add("análisis inexistente", (await call(x, "GET", "/api/analyses/an-000000000000"))[0], ok=(404,))
    t.add("consola de agentes", (await call(x, "GET", "/api/agent/console"))[0])                       # NEW-47
    t.add("diagnóstico de instalación", (await call(x, "GET", "/api/diagnostics/doctor"))[0])         # NEW-67
    t.add("diagnóstico: informe", (await call(x, "GET", "/api/diagnostics/doctor/report"))[0])
    t.add("informe diario", (await call(x, "GET", "/api/schedules/daily-report"))[0])                  # NEW-44
    t.add("informe diario inexistente", (await call(x, "GET", "/api/schedules/daily-report/2000-01-01"))[0], ok=(404,))
    t.add("huella mínima", (await call(x, "GET", "/api/power/footprint"))[0])                          # NEW-49
    t.add("asistente de instalación", (await call(x, "GET", "/api/models/setup", timeout=30))[0])     # NEW-50
    t.add("asistente inexistente", (await call(x, "GET", "/api/models/setup/no-existe"))[0], ok=(404,))
    return t

async def contratos_recientes(x: Ctx) -> Trace:
    """Ejercita validación y lecturas sin tocar jobs, artefactos ni terminales reales."""
    from uuid import uuid4

    missing = f"{Z}-{uuid4().hex}"
    t = Trace()
    post = (
        (f"/api/agent/jobs/{missing}/clarify", 404),
        (f"/api/art2/{missing}/assist", 404),
        (f"/api/art2/{missing}/data/ask", 404),
        (f"/api/art2/{missing}/generate", 404),
        (f"/api/art2/{missing}/page/complete", 404),
        (f"/api/art2/{missing}/sample", 404),
        (f"/api/art2/{missing}/sheet/fill", 404),
        ("/api/browser/read", 403),             # sin URL: no sale a la red
        ("/api/browser/repositories", 400),     # sin consulta: no sale a la red
        ("/api/files/checkpoints/0/confirm", 400),  # sin selección: no restaura
        ("/api/improve/file", 400),             # sin instrucción: no llama al modelo
        (f"/api/projects/{missing}/open-folder", 404),
        (f"/api/projects/{missing}/rules-preview", 400),
    )
    for path, status in post:
        t.add(path.replace(missing, "<inexistente>"), (await call(x, "POST", path, {}))[0], ok=(status,))
    terminal = f"/api/code/terminals/{missing}"
    t.add("terminal inexistente: renombrar", (await call(x, "PATCH", terminal, {}))[0], ok=(404,))
    t.add("terminal inexistente: cerrar", (await call(x, "DELETE", terminal))[0], ok=(404,))
    t.add("sistema: muestra", (await call(x, "GET", "/api/system/sample"))[0])
    t.add("sistema: procesos", (await call(x, "GET", "/api/system/processes"))[0])
    return t


async def entornos(x: Ctx) -> Trace:
    """Monta el dibujo de un esquema con los motores reales y ejercita las demás rutas sin guardar nada ni salir a la red."""
    from uuid import uuid4

    missing, t, base = f"{Z}-{uuid4().hex}", Trace(), "/api/studio"
    for ruta in ("catalog", "brands", "packs"):
        t.add(f"entornos: {ruta}", (await call(x, "GET", f"{base}/{ruta}"))[0])
    bp = {"env_type": "slides", "title": Z, "lang": "es", "sections": [{"id": "s1", "layout_id": "hero", "title": "Prueba", "subtitle": "Una línea"}]}
    st, d = await call(x, "POST", f"{base}/blueprint/check", {"blueprint": bp})
    t.add("entornos: esquema dibujado", st if st != 200 or (isinstance(d, dict) and d.get("previews")) else 204, ok=(200,), note="sin dibujo")
    t.add("entornos: cambiar de diseño", (await call(x, "POST", f"{base}/blueprint/relayout", {"blueprint": bp, "section": "s1", "layout_id": "quote_full"}))[0])
    for ruta in ("blueprint", "assemble", "brands", "style/clone", "data/profile", f"packs/{missing}"):     # sin datos: ni modelo, ni disco, ni red
        t.add(f"entornos: {ruta.replace(missing, '<inexistente>')} sin datos", (await call(x, "POST", f"{base}/{ruta}", {}))[0], ok=(400,))
    t.add("entornos: abrir un adjunto vacío", (await call(x, "POST", f"{base}/sources", {}))[0], ok=(400,))
    t.add("entornos: guía de lo que no existe", (await call(x, "PUT", f"{base}/{missing}/guide", {"text": "# x"}))[0], ok=(400, 404))
    for ruta in ("guide", "briefing"):
        t.add(f"entornos: quitar {ruta} de lo que no existe", (await call(x, "DELETE", f"{base}/{missing}/{ruta}"))[0], ok=(404,))
    t.add("entornos: marca inexistente", (await call(x, "PUT", f"{base}/brands/{missing}", {}))[0], ok=(400,))
    for ruta in ("brands", "packs"):
        t.add(f"entornos: borrar de {ruta} lo que no existe", (await call(x, "DELETE", f"{base}/{ruta}/{missing}"))[0], ok=(400,))
    for ruta in ("guide", "panel", "briefing", "briefing/audio", "check", "view", "slide?index=0", "chart?ref=0.0", "diff?base=1", "redline?base=1", "data/parquet", "links"):
        t.add(f"entornos: {ruta} inexistente", (await call(x, "GET", f"{base}/{missing}/{ruta}"))[0], ok=(404,))
    for ruta, cuerpo in (("improve", {}), ("restyle", {}), ("send", {"to": "docs"}), ("cut", {}), ("canvas", {}), ("links", {}), ("panel", {"action": "audio"}),
                         ("directions", {}), ("guide/fix", {}), ("design", {"edits": []}), ("slide", {"index": 0})):
        t.add(f"entornos: {ruta} inexistente", (await call(x, "POST", f"{base}/{missing}/{ruta}", cuerpo))[0], ok=(404,))
    t.add("entornos: paquete de entrega inexistente", (await call(x, "GET", f"/api/art/{missing}/bundle"))[0], ok=(404,))
    return t


CATALOGO = [
    ("Contratos HTTP", "Validación de rutas recientes y lectura del monitor del sistema", contratos_recientes, False),
    ("Entornos", "Temas, esquema dibujado, revisión, conversión y complementos, sin guardar nada", entornos, False),
    ("Maestro", "Bloques de memoria, proyectos canónicos, ejecuciones y aprobaciones", maestro_fases, False),
    ("Ajustes", "Ajustes y estado de la interfaz (leer, guardar, borrar)", ajustes, False),
    ("Chats", "Plantillas de prompt y chats guardados (crear, leer, buscar, renombrar, borrar)", chats, False),
    ("Skills", "Crear, usar y borrar una skill de usuario", skills, False),
    ("Memoria", "Todos los paneles de memoria y datos de perfil", memoria_extra, False),
    ("Archivos", "Escribir, crear carpeta, mover, listar, previsualizar, exportar y borrar", archivos_extra, False),
    ("Proyectos", "Subir, listar, leer y borrar archivos de un proyecto", proyectos, False),
    ("Código", "Registrar carpeta, git, puntos de control y terminal", codigo, False),
    ("Agente", "Herramientas, hooks, instrucciones y contexto del agente", agente_extra, False),
    ("Alertas y A/B", "Alertas y experimentos A/B", alertas_ab, False),
    ("Documentos", "Generar md, docx, pdf y xlsx", documentos, False),
    ("Otros módulos", "Orquestador, laboratorio, compartir, soporte, políticas, registro, tareas, voz, imágenes, visión", varios, False),
    ("Red", "Buscadores y prueba de red externa", proveedores, True),
    ("IA auxiliar", "Contrato de ADR, sandbox, feedback, contexto, investigar, mejorar, sugerir, resumen", ia_asistentes, False),
    ("Memoria", "Importar, núcleo, exclusiones, pendientes y deshacer", memoria_flujos, False),
    ("Skills", "Sugerir, borradores, versiones, exportar", skills_flujos, False),
    ("Tareas y registro", "Tareas programadas, registro de modelos y métricas", tareas_y_registro, False),
    ("Ajustes", "Búsqueda, SearXNG, diagnóstico, entrenamiento, política, modelos y MCP", ajustes_flujos, False),
    ("Agente", "Trabajos, resumen, sesiones, hooks e instrucciones", agente_flujos, False),
    ("Chats", "Búsqueda e importación de chats", chats_extra, False),
    ("Varios", "Copias, puntos de control, carpeta de trabajo, perfil y búsqueda en chats", sueltos, False),
    ("Código", "Repo git temporal: worktrees y MCP por carpeta", git_y_mcp, False),
    ("IA auxiliar", "Mejorar prompt, resumir, sugerir y generar ADR con el modelo", ia_con_modelo, True),
    ("Maestro v1.2", "Entornos, segundo plano, reglas, compromisos, firmas, catálogo MCP, aislamiento, búsqueda, memoria y RAG", maestro_v12, False),
]


async def todo(x: Ctx) -> None:
    run = x.run
    for grupo, nombre, fn, solo_completa in CATALOGO:
        if solo_completa and run.scope != "completa":
            continue
        run.total_est += 1

        async def f(fn=fn):
            return (await fn(x)).result()
        await run.step(grupo, nombre, f, timeout=240)
