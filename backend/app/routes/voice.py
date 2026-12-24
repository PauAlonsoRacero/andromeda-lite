"""
voice.py — /api/voice: dictado local para el chat por voz (1.3).

  GET  /api/voice/status                       {stt:{available,provider,reasons[]}, tts:"system"}
  GET  /api/voice/model                        catálogo, estado de la instalación y del paquete
  POST /api/voice/model/install {model, consent:true}   descarga el modelo (solo con consentimiento explícito)
  POST /api/voice/model/cancel                 cancela la descarga     DELETE /api/voice/model   borra el modelo
  POST /api/voice/transcribe?language=es|auto  multipart con el campo `audio` (webm/ogg/wav/mp4); devuelve {text}
  (multipart y no audio crudo: el middleware de seguridad solo admite JSON o multipart, F21)
Lectura en voz alta (TTS): por defecto la hacen las voces del sistema en el cliente. Opcionalmente, voz NEURONAL local con Piper
(media/tts_neural.py), instalada a petición:
  GET  /api/voice/tts                               motor, voces (instaladas o no) y estado de la descarga
  POST /api/voice/tts/install {voice, consent:true} instala el motor (si falta) y esa voz     POST /api/voice/tts/cancel
  DELETE /api/voice/tts/voice/{id}                  borra una voz                              DELETE /api/voice/tts   borra todo
  POST /api/voice/speak {text, lang, voice?, rate?} devuelve audio/wav (JSON: el middleware de seguridad solo admite JSON o multipart)
El audio no se conserva y en incógnito tampoco se registra nada.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from app.media import voice as v
from app.media import tts_neural as tts
from app.media import voice_install as vi

logger = logging.getLogger("andromeda.voice")
router = APIRouter(prefix="/api/voice", tags=["Voice"])
EXT = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/wav": ".wav", "audio/x-wav": ".wav",
       "audio/mp4": ".mp4", "audio/mpeg": ".mp3"}


def _data_dir():
    from app.routes.agent import _data_dir as d
    return d()


def _engine(request: Request):
    custom = getattr(request.app.state, "voice_engines", None)      # inyectable en pruebas
    return v.pick(_data_dir(), custom)


@router.get("/status")
async def status(request: Request) -> JSONResponse:
    eng, reasons = _engine(request)
    return JSONResponse({"stt": {"available": eng is not None, "provider": getattr(eng, "name", None), "reasons": reasons},
                         "tts": "system", "languages": sorted(v.LANGS)})


@router.post("/transcribe")
async def transcribe(request: Request, audio: UploadFile = File(...), language: str = Query("auto")) -> JSONResponse:
    if language not in v.LANGS:
        raise HTTPException(422, "idioma no admitido")
    eng, reasons = _engine(request)
    if eng is None:
        raise HTTPException(503, "El dictado local no está disponible: " + "; ".join(reasons))
    ctype = (audio.content_type or "").split(";")[0].strip().lower()
    data = await audio.read(v.MAX_BYTES + 1)       # nunca más de MAX_BYTES + 1 en memoria
    try:
        text = await run_in_threadpool(v.transcribe_bytes, eng, data, language, _data_dir() / "tmp", EXT.get(ctype, ".webm"))
    except v.VoiceError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JSONResponse({"text": text, "provider": eng.name})


@router.get("/model")
async def model_info() -> JSONResponse:
    return JSONResponse(vi.info(_data_dir()))


@router.post("/model/install")
async def model_install(request: Request, body: dict = Body(...)) -> JSONResponse:
    if body.get("consent") is not True:
        raise HTTPException(422, "Hace falta tu consentimiento explícito para descargar el modelo.")
    model = body.get("model") or vi.DEFAULT_MODEL
    if model not in vi.CATALOG:
        raise HTTPException(422, "modelo no admitido")
    from app.security.netpolicy import OfflineError, policy
    if policy.offline():
        raise HTTPException(409, "El modo «Sin red» o la salida de red de Capacidades está desactivada: no se puede descargar.")
    if vi.installed(_data_dir()):
        raise HTTPException(409, "El modelo ya está instalado.")

    def guard(purpose, url, detail=""):
        try:
            policy.guard(purpose, url, detail)
        except OfflineError as exc:
            raise RuntimeError(str(exc)) from exc
    if not vi.start(_data_dir(), model, guard):
        raise HTTPException(409, "Ya hay una descarga en curso.")
    logger.info(f"Descarga del modelo de dictado '{model}' iniciada con consentimiento")
    return JSONResponse({"started": True, "model": model}, status_code=202)


@router.post("/model/cancel")
async def model_cancel() -> JSONResponse:
    return JSONResponse({"cancelled": vi.cancel()})


@router.delete("/model")
async def model_delete() -> JSONResponse:
    return JSONResponse({"removed": vi.remove(_data_dir())})


# ── Voz neuronal local (Piper) ────────────────────────────────────────────────────────────────────
@router.get("/tts")
async def tts_info() -> JSONResponse:
    return JSONResponse(tts.info(_data_dir()))


@router.post("/tts/install")
async def tts_install(body: dict = Body(...)) -> JSONResponse:
    if body.get("consent") is not True:
        raise HTTPException(422, "Hace falta tu consentimiento explícito para descargar el motor y la voz.")
    vid = body.get("voice")
    if vid not in tts.CATALOG:
        raise HTTPException(422, "voz no admitida")
    if tts.platform_key() not in tts.ENGINE and tts.engine_bin(_data_dir()) is None:
        raise HTTPException(409, "No hay motor de voz neuronal para esta plataforma.")
    from app.security.netpolicy import OfflineError, policy
    if policy.offline():
        raise HTTPException(409, "El modo «Sin red» o la salida de red de Capacidades está desactivada: no se puede descargar.")
    if tts.voice_installed(_data_dir(), vid):
        raise HTTPException(409, "La voz ya está instalada.")

    def guard(purpose, url, detail=""):
        try:
            policy.guard(purpose, url, detail)
        except OfflineError as exc:
            raise RuntimeError(str(exc)) from exc
    if not tts.start(_data_dir(), vid, guard):
        raise HTTPException(409, "Ya hay una descarga en curso.")
    logger.info(f"Descarga de la voz neuronal '{vid}' iniciada con consentimiento")
    return JSONResponse({"started": True, "voice": vid}, status_code=202)


@router.post("/tts/cancel")
async def tts_cancel() -> JSONResponse:
    return JSONResponse({"cancelled": tts.cancel()})


@router.delete("/tts/voice/{vid}")
async def tts_remove_voice(vid: str) -> JSONResponse:
    if vid not in tts.CATALOG:
        raise HTTPException(404, "voz desconocida")
    return JSONResponse({"removed": tts.remove_voice(_data_dir(), vid)})


@router.delete("/tts")
async def tts_remove_all() -> JSONResponse:
    return JSONResponse({"removed": tts.remove_all(_data_dir())})


@router.post("/speak")
async def speak(body: dict = Body(...)) -> Response:
    text = str(body.get("text") or "")
    lang = str(body.get("lang") or "")
    d = _data_dir()
    vid = tts.voice_for(d, lang, str(body.get("voice") or ""))
    if vid is None:
        raise HTTPException(404, "No hay una voz neuronal instalada para ese idioma.")
    try:
        rate = float(body.get("rate") or 1.0)
    except (TypeError, ValueError):
        raise HTTPException(422, "velocidad no válida") from None
    try:
        wav = await run_in_threadpool(tts.synthesize, d, vid, text, rate)
    except tts.TtsError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ── NEW-21: voz mientras una tarea trabaja ──────────────────────────────────────────────────────────────────────────────────
def _verr(http_status: int, code: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=http_status, content={"error": code, "error_key": "err." + code, **extra})


@router.post("/intent")
async def voice_intent(request: Request) -> JSONResponse:
    """Body {text, run_id?, id?}: texto YA transcrito (local). Decide la intención y la aplica al run correcto. Nunca guarda el texto."""
    from app.agent import voice_intents as vi_
    from app.agent.jobs import ACTIVE
    from app.routes.agent import _jobs
    try:
        b = await request.json()
    except Exception:                                    # noqa: BLE001
        b = None
    if not isinstance(b, dict):
        return _verr(400, "voice_bad_request")
    text = str(b.get("text") or "").strip()
    if not text:
        return _verr(400, "voice_empty")             # micrófono perdido / nada dictado: no se toca ningún trabajo
    jm = _jobs(request)
    rid = str(b.get("run_id") or "")
    activos = [j for j in jm.list(active_only=True) if jm.get(j["id"]) is not None]
    job = jm.get(rid) if rid else None
    if rid and job is None:
        return _verr(404, "voice_run_not_found")
    c = vi_.classify(text, active=job is not None or (not rid and bool(activos)))   # nombrar un run = hablarle a ese run (aunque ya terminó)
    intent = c["intent"]
    logger.info("voz: intención %s", intent)          # solo la intención: nunca el texto dictado
    if intent in ("stop_speech", "new_task", "unclear"):
        return JSONResponse({"intent": intent, "action": intent, "run_id": rid or None, "text": c["text"] if intent != "stop_speech" else "",
                             "job_untouched": True})
    if job is None:
        if not activos:
            return _verr(409, "voice_no_active_run", intent=intent)
        if len(activos) > 1:
            return _verr(409, "voice_run_ambiguous", intent=intent,
                         runs=[{"id": j["id"], "title": j.get("title") or ""} for j in activos])
        job = jm.get(activos[0]["id"])
    if intent == "progress":
        return JSONResponse({"intent": intent, "action": "progress", "run_id": job.id, "progress": vi_.progress_summary(job)})
    if job.status not in ACTIVE:
        return _verr(409, "voice_run_finished", intent=intent, run_id=job.id, status=job.status)   # redirección tardía: nada se aplica
    n = int(job.meta.get("voice_intents") or 0)
    if n >= vi_.MAX_PER_RUN:
        return _verr(429, "voice_quota", intent=intent)
    job.meta["voice_intents"] = n + 1
    if intent == "cancel_task":
        return JSONResponse({"intent": intent, "action": "cancel_task", "run_id": job.id, "cancelled": jm.cancel(job.id)})
    if intent == "aside":
        return JSONResponse({"intent": intent, "action": "aside", "run_id": job.id, "text": c["text"]})
    from app.core.runs.mailbox import MailboxError
    from app.core.runs.mailbox_registry import mailbox_for
    mb = mailbox_for(job.id, incognito=bool(job.meta.get("incognito")))
    if mb is None:
        return _verr(404, "voice_run_not_found")
    try:
        m = mb.post("change_goal", c["text"], run_id=job.id, msg_id=str(b.get("id") or "") or None)
    except MailboxError:
        return _verr(400, "voice_bad_request")
    return JSONResponse({"intent": intent, "action": "redirect_task", "run_id": job.id, "message_id": m["id"],
                         "applies": "next_safe_point", "reauthorize": True})
