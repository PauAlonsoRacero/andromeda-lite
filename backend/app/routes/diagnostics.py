"""
routes/diagnostics.py — API del panel de diagnóstico.

Permite ver desde la interfaz qué está haciendo Andromeda por dentro: qué
prompt recibió el modelo, si se buscó en internet y por qué, qué devolvió cada
motor, qué recuerdos se recuperaron y cuánto tardó cada paso.

El registro vive solo en memoria y está apagado por defecto.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import logging
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.observability import diagnostics as diag

logger = logging.getLogger("andromeda.routes.diagnostics")
router = APIRouter(prefix="/api/diagnostics", tags=["diagnostics"])


@router.get("")
async def get_state() -> JSONResponse:
    """Estado del registro y si el panel debe mostrarse.

    `available` decide si aparece la entrada en el menú. Se muestra cuando se
    arrancó con ANDROMEDA_DIAGNOSTICS=1 o cuando el registro ya está activo, de
    modo que la aplicación publicada no enseña el panel por defecto.
    """
    import os
    estado = diag.stats()

    # Versión publicada: el panel solo aparece al arrancar con
    # ANDROMEDA_DIAGNOSTICS=1 (o si el registro ya está activo). Expone los
    # prompts completos y variables de entorno: no debe verlo cualquiera.
    estado["available"] = True                 # versión de pruebas: la consola siempre está disponible
    estado["file"] = diag.file_path()
    estado["content_logging"] = diag.content_logging_enabled()
    estado["content_until"] = diag.content_logging_until()     # N-06: la interfaz enseña hasta cuándo
    from app.core import periodic, processes
    estado["periodic"] = periodic.stats()                       # CORE-05: coste de las tareas periódicas
    estado["children"] = [{"owner": c.owner, "pid": c.pid} for c in processes.children()]
    from app.providers import single_model as _sm
    estado["un_solo_llm_fallos"] = _sm.failure_stats()        # B4: veces que no se pudo garantizar «un solo LLM»
    return JSONResponse(estado)


@router.put("")
async def set_state(request: Request) -> JSONResponse:
    """Activa o desactiva el registro. Al desactivar se vacía la memoria."""
    body = await request.json()
    activo = bool(body.get("enabled", False))
    diag.set_enabled(activo)
    if "content" in body or not activo:      # «con contenido»: decisión explícita, nunca implícita; al apagar el registro se apaga
        diag.set_content_logging(bool(body.get("content")) and activo)
    diag.log("system", "registro de diagnóstico activado", level="success")
    return JSONResponse(diag.stats())


@router.get("/events")
async def get_events(since: int = 0, category: str = "", level: str = "") -> JSONResponse:
    """Eventos nuevos desde `since`.

    La interfaz sondea con el último número de secuencia que tiene, de forma que
    solo viaja lo nuevo en lugar del registro entero cada vez.
    """
    eventos = diag.get_events(since_seq=since, category=category, level=level)
    return JSONResponse({
        "events": eventos,
        "last_seq": eventos[-1]["seq"] if eventos else since,
        "enabled": diag.is_enabled(),
    })


@router.post("/client")
async def client_event(request: Request) -> JSONResponse:
    """Eventos de la propia pantalla (clics, cambios, peticiones, errores). Acepta uno o un lote `{events:[…]}`."""
    body = await request.json()
    lote = body.get("events") if isinstance(body, dict) and isinstance(body.get("events"), list) else [body]
    for ev in lote[:300]:
        if not isinstance(ev, dict):
            continue
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        nombre = str(ev.get("event") or "")
        if not diag.content_logging_enabled():                    # SA5-02: la consulta de cada fetch y el valor de cada ajuste son contenido
            data = {k: v for k, v in data.items() if k != "query"}
            if nombre.startswith("ajuste ·"):
                data = {k: (f"[{len(str(v))} caracteres]" if k in ("de", "a") and v else v) for k, v in data.items()}
        if isinstance(ev.get("t"), (int, float)):
            data = {**data, "hora_pantalla": ev["t"]}
        diag.log("pantalla", str(ev.get("event") or "evento")[:200], detail=str(ev.get("detail") or "")[:8000], private=True,
                 data=data, level=str(ev.get("level") or "info")[:10])
    return JSONResponse({"ok": True, "n": len(lote)})


@router.delete("/files")
async def delete_log_files() -> JSONResponse:
    """Borra del disco el registro (diagnostics*.jsonl) y vacía la memoria."""
    n = diag.delete_files()
    diag.clear()
    return JSONResponse({"deleted": n})


@router.delete("/events")
async def clear_events() -> JSONResponse:
    """Vacía el registro. Útil antes de reproducir un fallo concreto."""
    diag.clear()
    return JSONResponse({"cleared": True})


def _cola_ollama(lineas: int = 300) -> str:
    """Últimas líneas de ollama-serve.log (lo escribe desktop.py cuando Andromeda lanza Ollama). Sin él, un cierre de Ollama
    no dejaba rastro en el diagnóstico (registro de Pau, 06/11/2026). Vacío si Ollama lo lanzó el usuario."""
    import os
    from pathlib import Path

    d = os.environ.get("ANDROMEDA_DATA_DIR")
    if not d:
        return ""
    p = Path(d) / "ollama-serve.log"
    try:
        if not p.is_file():
            return ""
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - 200_000))
            cola = f.read().decode("utf-8", errors="replace").splitlines()[-lineas:]
    except OSError:
        return ""
    return "\n\n" + "=" * 78 + f"\nOLLAMA (últimas {len(cola)} líneas de ollama-serve.log)\n\n" + "\n".join(cola) + "\n"


@router.get("/export", response_class=PlainTextResponse)
async def export_text(request: Request) -> PlainTextResponse:
    """Registro completo en texto plano, listo para copiar o guardar.

    Incluye la foto del sistema al principio: sin saber qué hardware hay, qué
    modelos están cargados y qué capacidades están activas, el registro de
    eventos se interpreta a medias.
    """
    import json

    try:
        foto = (await snapshot(request)).body.decode("utf-8")
        cabecera = [
            "ESTADO DEL SISTEMA",
            "-" * 78,
            json.dumps(json.loads(foto), indent=2, ensure_ascii=False),
            "",
            "=" * 78,
            "EVENTOS",
            "",
        ]
    except Exception as exc:                              # noqa: BLE001
        cabecera = [f"(no se pudo obtener el estado del sistema: {exc})", ""]

    return PlainTextResponse(
        "\n".join(cabecera) + "\n" + diag.as_text() + _cola_ollama(),
        headers={"Content-Disposition": 'attachment; filename="andromeda-diagnostico.txt"'},
    )


@router.get("/snapshot")
async def snapshot(request: Request) -> JSONResponse:
    """Foto del estado del sistema, sin depender de que el registro esté activo.

    Es lo primero que conviene mirar ante un fallo: responde a "¿está esto
    encendido?" para cada capacidad, en una sola llamada.
    """
    import os
    import sys

    st = request.app.state
    from app.platform_support.flags import get_flag

    def _tiene(nombre: str) -> bool:
        return getattr(st, nombre, None) is not None

    try:
        modelos = list(getattr(getattr(st, "registry", None), "available_models", []) or [])
    except Exception:                                     # noqa: BLE001
        modelos = []

    mcp = getattr(st, "mcp_manager", None)
    try:
        conectados = list(getattr(mcp, "_clients", {}) or {}) if mcp else []
    except Exception:                                     # noqa: BLE001
        conectados = []

    cargados = await _ollama_ps(getattr(st.settings, "ollama_base_url", ""))
    return JSONResponse({
        "ollama_cargados_ahora": cargados,
        "embeddings_modelo": await _embeddings_info(st),
        "capacidades": {
            "red": get_flag(st.settings, "andromeda_network_egress"),
            "creacion_archivos": get_flag(st.settings, "andromeda_file_creation"),
            "memoria_semantica": _tiene("memory_store"),
            "perfil_memoria": _tiene("memory_profile"),
            "documentos_rag": _tiene("rag_index"),
            "skills": _tiene("skill_registry"),
        },
        "ollama": {
            "modelos": modelos,
            "url": getattr(st.settings, "ollama_base_url", ""),
            "keep_alive": os.environ.get("ANDROMEDA_KEEP_ALIVE", "30m"),
        },
        "memoria_por_significado": __import__("app.memory.semantic_setup", fromlist=["STATE"]).STATE,
        "mcp": {
            "conectados": conectados, "total": len(conectados),
            # Las integradas (archivos) están siempre; se cuentan aparte para no
            # confundirlas con conectores.
            "herramientas_integradas": sum(
                1 for t in (getattr(mcp, "tools", []) or [])
                if getattr(t, "server_id", "") == "builtin-fs") if mcp else 0,
            "bucle_de_herramientas_activo": bool(getattr(mcp, "has_external_tools", False)),
        },
        "buscador": {
            "searxng_propio": os.environ.get("ANDROMEDA_SEARXNG_URL", ""),
            "instancia_activa": getattr(
                __import__("app.core.web_search", fromlist=["x"]),
                "_searxng_working", None) or "",
        },
        "entorno": {
            "python": sys.version.split()[0],
            "plataforma": sys.platform,
            "empaquetada": bool(getattr(sys, "frozen", False)),
            "workspace": os.environ.get("ANDROMEDA_WORKSPACE", ""),
            "data_dir": os.environ.get("ANDROMEDA_DATA_DIR", ""),
            "idioma": os.environ.get("ANDROMEDA_LANGUAGE", ""),
            # Todas las variables ANDROMEDA_*: si algo está configurado de forma
            # rara, aquí se ve. Las que puedan llevar secretos se ocultan.
            "variables": {
                k: ("(oculto)" if any(x in k.upper() for x in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
                    else v)
                for k, v in sorted(os.environ.items())
                if k.startswith("ANDROMEDA_") or k.startswith("OLLAMA_")
            },
        },
        "hardware": _hardware(st),
        "recursos": _recursos(),
        "disco": _disco(),
    })


async def _embeddings_info(st) -> dict:
    """Qué modelo de embeddings se usa y si hay uno mejor sin instalar (la lista de prioridad solo elige entre los INSTALADOS)."""
    try:
        from app.memory import embeddings as emb
        store = getattr(st, "memory_store", None)
        activo = getattr(getattr(store, "embed", None), "model", None)
        base = getattr(st.settings, "ollama_base_url", "")
        instalados = await emb.EmbedClient(base).list_installed() if base else []
        mejor = "bge-m3"          # multilingüe (es/ca/de/fr/zh), ~1,2 GB; qwen3-embedding es mayor y con licencia por verificar
        elegido = emb.choose_model(instalados, forced=os.environ.get("ANDROMEDA_EMBED_MODEL") or None)
        return {"activo": activo, "elegido_entre_instalados": elegido,
                "prioridad": [s.name for s in emb.PRIORITY],
                "mejor_candidato": mejor,
                "mejor_instalado": any(emb.base_name(n) == mejor for n in instalados),
                "para_instalar_el_mejor": f"ollama pull {mejor}",
                "nota": "Solo se usa un modelo de embeddings si está instalado; cambiar de modelo reindexa la memoria sola (segundo plano)."}
    except Exception as exc:                              # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}


async def _ollama_ps(base: str) -> dict:
    """Qué modelos tiene Ollama EN MEMORIA ahora mismo (y cuánto ocupan): responde a «¿por qué hay dos modelos grandes cargados?»."""
    if not base:
        return {"error": "sin URL de Ollama"}
    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as c:
            r = await c.get(base.rstrip("/") + "/api/ps")
            r.raise_for_status()
            ms = r.json().get("models", [])
        from app.providers.single_model import get_active, is_embedding
        lst = [{"nombre": m.get("name"), "tipo": "embedding" if is_embedding(m.get("name")) else "llm",
                "tamano_gb": round((m.get("size") or 0) / 1e9, 2),
                "en_vram_gb": round((m.get("size_vram") or 0) / 1e9, 2), "caduca": m.get("expires_at")} for m in ms]
        llms = [m for m in lst if m["tipo"] == "llm"]
        from app.providers.single_model import failure_stats
        return {"total": len(ms), "llms_cargados": len(llms), "activo": get_active(), "fallos_un_solo_llm": failure_stats(),
                "aviso": ("HAY MÁS DE UN LLM CARGADO (en Lite solo debería haber uno)" if len(llms) > 1 else None),
                "llms": llms, "embeddings": [m for m in lst if m["tipo"] == "embedding"], "modelos": lst}
    except Exception as exc:                              # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}


def _hardware(st) -> dict:
    """Qué equipo detectó Andromeda: explica las decisiones de rendimiento."""
    hw = getattr(st, "hardware", None)
    if hw is None:
        return {}
    datos = {
        "cpu": getattr(hw, "cpu_model", ""),
        "nucleos": getattr(hw, "cpu_cores", 0),
        "ram_gb": getattr(hw, "ram_total_gb", 0),
        "vram_gb": getattr(hw, "total_vram_gb", 0),
        "aceleracion": getattr(hw, "acceleration", ""),
        "tier": getattr(hw, "max_tier", None),
    }
    # Y qué parámetros se derivan de ese hardware, que es lo que de verdad
    # llega a Ollama en cada petición.
    try:
        from app.providers.inference_tuning import build_options, recommended_server_env
        datos["opciones_calculadas"] = build_options(
            {},
            vram_gb=float(datos["vram_gb"] or 0),
            ram_gb=float(datos["ram_gb"] or 0),
            cpu_cores=int(datos["nucleos"] or 0),
            acceleration=str(datos["aceleracion"] or ""),
        )
        datos["recomendado_en_ollama"] = recommended_server_env(
            float(datos["vram_gb"] or 0), str(datos["aceleracion"] or ""))
        import sys

        from app.providers.inference_tuning import server_env_steps
        datos["pasos_para_aplicarlo"] = server_env_steps(datos["recomendado_en_ollama"], sys.platform)
    except Exception:                                     # noqa: BLE001
        pass
    return datos


def _disco() -> dict:
    """Espacio libre donde viven los modelos y los datos (F50: la actualización en segundo plano de modelos duplica archivos)."""
    import shutil
    from pathlib import Path
    out = {}
    cand = {"modelos_ollama": os.environ.get("OLLAMA_MODELS") or str(Path.home() / ".ollama"),
            "datos_andromeda": str(_paths.data_dir())}
    for k, ruta in cand.items():
        p = Path(ruta)
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            libre = shutil.disk_usage(p).free / 1024 ** 3
            out[k] = {"ruta": ruta.replace(str(Path.home()), "~"), "libre_gb": round(libre, 1)}
            if libre < 15:
                out[k]["aviso"] = ("Queda poco espacio: Ollama puede duplicar archivos al actualizar modelos en segundo plano. "
                                   "Libera espacio o borra modelos que no uses (ollama rm).")
        except OSError:
            pass
    return out


_PROC = None


def _recursos() -> dict:
    """Uso de CPU y memoria del proceso: detecta fugas y saturación.

    N6: sin `interval=` (dormía 2×100 ms DENTRO del bucle de eventos). Con interval=None psutil
    devuelve el uso desde la llamada anterior; el objeto Process se guarda para que esa referencia exista.
    La primera llamada de la sesión da 0,0 (calentamiento), y el panel sondea cada pocos segundos."""
    global _PROC
    try:
        import psutil
        if _PROC is None:
            _PROC = psutil.Process()
            _PROC.cpu_percent(None)
            psutil.cpu_percent(None)
        p = _PROC
        return {
            "cpu_proceso_pct": p.cpu_percent(None),
            "cpu_sistema_pct": psutil.cpu_percent(None),
            "memoria_proceso_mb": round(p.memory_info().rss / 1024 / 1024, 1),
            "memoria_sistema_pct": psutil.virtual_memory().percent,
            "hilos": p.num_threads(),
            "descriptores": p.num_fds() if hasattr(p, "num_fds") else None,
        }
    except Exception:                                     # noqa: BLE001
        return {}


# ── «Prueba»: recorre la app entera y genera un informe ─────────────────────────────────────────
@router.post("/selftest")
async def selftest_start(request: Request) -> JSONResponse:
    """Body: {"passes": 1|2, "scope": "rapida"|"completa"}. Devuelve el estado inicial."""
    from app.diagnostics import selftest_flow as sf
    try:
        body = await request.json()
    except Exception:                                         # noqa: BLE001
        body = {}
    try:
        fwd = {k: v for k, v in request.headers.items() if k.lower() in ("authorization", "cookie", "x-andromeda-token")}
        run = sf.start(request.app, int(body.get("passes") or 2), str(body.get("scope") or "completa"), str(request.base_url), fwd)
    except RuntimeError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    return JSONResponse(run.view())


@router.get("/selftest")
async def selftest_state(since: int = 0) -> JSONResponse:
    """Progreso en vivo (resultados nuevos desde `since`)."""
    from app.diagnostics import selftest_flow as sf
    run = sf.current()
    if run is None:
        return JSONResponse({"status": "idle"})
    return JSONResponse(run.view(since))


@router.delete("/selftest")
async def selftest_cancel() -> JSONResponse:
    from app.diagnostics import selftest_flow as sf
    run = sf.current()
    if run is None or run.status not in ("starting", "running"):
        return JSONResponse({"cancelled": False})
    run.cancel.set()
    task = getattr(run, "task", None)
    if task and not task.done():
        task.cancel()
    return JSONResponse({"cancelled": True})


@router.get("/selftest/reports")
async def selftest_reports() -> JSONResponse:
    from app.diagnostics.selftest import data_dir
    d = data_dir()
    items = sorted(d.glob("prueba-*.md"), reverse=True) if d.exists() else []
    return JSONResponse({"dir": str(d), "reports": [{"id": p.stem.replace("prueba-", ""), "bytes": p.stat().st_size} for p in items[:30]]})


@router.get("/selftest/report", response_class=PlainTextResponse)
async def selftest_report(fmt: str = "md", id: str = "", download: int = 0) -> PlainTextResponse:
    """Informe terminado (el último, o el `id` indicado). fmt = md | json."""
    from app.diagnostics import selftest_flow as sf
    from app.diagnostics.selftest import data_dir
    ext = "json" if fmt == "json" else "md"
    resp = await _selftest_report_body(sf, data_dir, ext, id)
    if download and resp.status_code == 200:
        resp.headers["Content-Disposition"] = f'attachment; filename="andromeda-prueba-{id or "ultimo"}.{ext}"'
    return resp


async def _selftest_report_body(sf, data_dir, ext: str, id: str) -> PlainTextResponse:
    if not id:
        run = sf.current()
        if run is not None and run.report_paths:
            p = run.report_paths.get(ext)
            return PlainTextResponse(open(p, encoding="utf-8").read() if p else "", media_type="application/json" if ext == "json" else "text/markdown")
        arch = sorted(data_dir().glob(f"prueba-*.{ext}"), reverse=True) if data_dir().exists() else []
        if not arch:
            return PlainTextResponse("Aún no hay informes.", status_code=404)
        return PlainTextResponse(arch[0].read_text(encoding="utf-8"), media_type="application/json" if ext == "json" else "text/markdown")
    if not id.replace("-", "").isdigit():
        return PlainTextResponse("id no válido", status_code=400)
    f = data_dir() / f"prueba-{id}.{ext}"
    if not f.exists():
        return PlainTextResponse("No existe ese informe.", status_code=404)
    return PlainTextResponse(f.read_text(encoding="utf-8"), media_type="application/json" if ext == "json" else "text/markdown")


@router.post("/selftest/save")
async def selftest_save(request: Request) -> JSONResponse:
    """Copia el informe a la carpeta Descargas (en escritorio no hay gestor de descargas: un <a download> deja al usuario atrapado).
    Body: {"fmt": "md"|"json"|"all", "id": "", "reveal": false}. Devuelve las rutas escritas."""
    import shutil

    from app.core.storage_report import open_in_file_manager
    from app.diagnostics import selftest_flow as sf
    from app.diagnostics.selftest import data_dir
    from app.routes.save_file import _downloads_dir, _unique_path
    try:
        body = await request.json()
    except Exception:                                         # noqa: BLE001
        body = {}
    fmt = str(body.get("fmt") or "md")
    rid = str(body.get("id") or "")
    run = sf.current()
    if not rid and run is not None and run.report_paths and all(__import__("pathlib").Path(v).is_file() for v in run.report_paths.values()):   # el informe puede haberse borrado
        origen = dict(run.report_paths)
    else:
        arch = sorted(data_dir().glob("prueba-*.md"), reverse=True) if data_dir().exists() else []
        stem = f"prueba-{rid}" if rid else (arch[0].stem if arch else "")
        if not stem or (rid and not rid.replace("-", "").isdigit()):
            return JSONResponse(status_code=404, content={"error": "Aún no hay informes.", "error_key": "err.not_found"})
        origen = {e: str(data_dir() / f"{stem}.{e}") for e in ("md", "json")}
    out = []
    try:
        for ext in (("md", "json") if fmt == "all" else (("json",) if fmt == "json" else ("md",))):
            src = origen.get(ext)
            if not src:
                continue
            dst = _unique_path(_downloads_dir(), f"andromeda-{__import__('pathlib').Path(src).name}")
            shutil.copyfile(src, dst)
            out.append(str(dst))
    except OSError as exc:
        return JSONResponse(status_code=500, content={"error": f"No se pudo guardar: {exc}"})
    if not out:
        return JSONResponse(status_code=404, content={"error": "No existe ese informe.", "error_key": "err.not_found"})
    if body.get("reveal"):
        open_in_file_manager(__import__("pathlib").Path(out[0]).parent)
    return JSONResponse({"saved": True, "paths": out})


@router.get("/local")
async def local_diagnosis(request: Request, export: bool = False) -> JSONResponse:
    """P75: diagnóstico local (observado/estimado/desconocido). No instala, no descarga, no repara. `export=1` escribe un
    informe sanitizado en la carpeta de datos y devuelve su ruta."""
    from app.execution import sandbox
    from app.core import diagnosis
    from app.routes.agent import _data_dir
    st = request.app.state
    tags = None
    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as c:
            r = await c.get(f"{st.settings.ollama_base_url.rstrip('/')}/api/tags")
            tags = r.json() if r.status_code == 200 else None
    except Exception:                                              # noqa: BLE001 — caído = dato, no error
        tags = None
    wanted = []
    try:
        wanted = [m for m in (getattr(st, "active_models", None) or []) if isinstance(m, str)]
    except Exception:                                              # noqa: BLE001
        pass
    import asyncio
    try:
        info = await asyncio.to_thread(sandbox.detect)             # puede lanzar procesos: fuera del bucle de eventos
        efectivo = {"sandbox": info.kind}
    except Exception:                                              # noqa: BLE001
        efectivo = {}
    rep = await asyncio.to_thread(lambda: diagnosis.run(hw=getattr(st, "hardware", None), data_dir=_data_dir(), tags=tags, wanted=wanted,
                                                        requested={"sandbox": sandbox.policy()}, effective=efectivo,
                                                        sandbox_kind=efectivo.get("sandbox")))
    if export:
        p = diagnosis.export(rep, _data_dir() / "diagnostico-local.json")
        rep["export_path"] = str(p)
    return JSONResponse(rep)


# ── NEW-67: diagnóstico y reparación guiada (solo lectura salvo «aplicar», que exige la huella mostrada y se puede deshacer) ──
def _doctor_ctx(request: Request) -> dict:
    st = request.app.state
    return {"version": str(getattr(request.app, "version", "") or ""), "read_only": getattr(st, "read_only_reason", None)}


@router.get("/doctor")
async def doctor_view(request: Request) -> JSONResponse:
    """NEW-67: comprobaciones de la instalación con su corrección propuesta (vista previa + `confirm`). No cambia nada."""
    from app.control_plane import doctor
    return JSONResponse(doctor.run(_paths.data_dir(), **_doctor_ctx(request)))


@router.get("/doctor/report")
async def doctor_report(request: Request) -> PlainTextResponse:
    """NEW-67: informe para compartir, saneado (sin secretos ni rutas personales)."""
    from app.control_plane import doctor
    return PlainTextResponse(doctor.shareable(doctor.run(_paths.data_dir(), **_doctor_ctx(request))))


@router.post("/doctor/apply")
async def doctor_apply(request: Request) -> JSONResponse:
    """NEW-67: aplica una corrección. Body {fix, confirm}. Huella distinta de la mostrada → 409 `err.doctor_confirm`. Nunca borra:
    aparta lo sustituido y devuelve `undo_id`."""
    from app.control_plane import doctor
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        return JSONResponse(doctor.apply(_paths.data_dir(), str(body.get("fix") or ""), body.get("confirm"), **_doctor_ctx(request)))
    except doctor.DoctorError as exc:
        code = 409 if exc.key in ("err.doctor_confirm", "err.doctor_exists") else 404 if exc.key == "err.doctor_no_fix" else 400
        return JSONResponse(status_code=code, content={"error": "doctor", "error_key": exc.key})


@router.post("/doctor/undo")
async def doctor_undo(request: Request) -> JSONResponse:
    """NEW-67: deshace una corrección aplicada (body {undo_id})."""
    from app.control_plane import doctor
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        return JSONResponse(doctor.undo(_paths.data_dir(), str((body or {}).get("undo_id") or "")))
    except doctor.DoctorError as exc:
        return JSONResponse(status_code=404, content={"error": "doctor", "error_key": exc.key})


# ── PMN-025: energía y suspensión (el escritorio avisa si puede; si no, se lee por feature detection) ──
@router.get("/power")
async def power_state() -> JSONResponse:
    """Estado de energía/suspensión visible («en pausa por batería») y qué fuentes existen aquí. Solo lectura."""
    from app.core import power_policy as pp
    snap = pp.refresh(pp.POLICY)
    return JSONResponse({**snap, "providers": pp.detect_providers()})


@router.post("/power")
async def power_event(request: Request) -> JSONResponse:
    """Evento de energía enviado por el shell nativo (`suspend|resume|ac|battery`, `pct` opcional). Un evento desconocido → 400.
    Solo puede PAUSAR trabajo de fondo; no concede ni cambia permisos."""
    from app.core import power_policy as pp
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    if isinstance(body.get("config"), dict):             # límites configurables (en memoria; se sanean: valores raros → por defecto)
        pp.POLICY.configure(body["config"])
        if not body.get("event"):
            return JSONResponse(pp.POLICY.snapshot())
    ev = str(body.get("event") or "")
    if not pp.POLICY.handle_event(ev, body.get("pct")):
        return JSONResponse(status_code=400, content={"error": "power", "error_key": "err.power_event", "events": list(pp.EVENTS)})
    return JSONResponse(pp.POLICY.snapshot())


# ── PMN-031 / PMN-032: compatibilidad de escritorio y onboarding (solo lectura, sin secretos) ──
@router.get("/compat")
async def compat(request: Request) -> JSONResponse:
    """Informe de compatibilidad: versión, runtime, motor web y funciones disponible/denegada/no soportada. NO prueba soporte en SO real."""
    from app.core import compat_report as cr
    guilib = None
    try:
        import webview                                   # solo si ya está cargado por el shell; no se abre ninguna ventana
        guilib = getattr(webview, "guilib", None) and getattr(webview.guilib, "__name__", "").rsplit(".", 1)[-1]
        guilib = {"cocoa": "cocoa", "edgechromium": "edgechromium"}.get(guilib or "", None)
    except Exception:                                    # noqa: BLE001
        guilib = None
    return JSONResponse(cr.build(app_version=str(getattr(request.app, "version", "") or ""), guilib=guilib))


@router.get("/onboarding")
async def onboarding_info() -> JSONResponse:
    """Objetivos con presets, orientación y estado de funciones (implementado/cableado/probado/roadmap). No cambia ningún ajuste."""
    from app.core import setup_wizard as sw
    return JSONResponse({**sw.onboarding(), "demo": sw.demo_memory_script()})
