"""
images.py — /api/images: generación de imágenes local (1.3).

  GET  /api/images/models            modelos instalados que declaran capacidad de imagen + sugeridos
  POST /api/images/generate          {prompt, model?, width?, height?, steps?, seed?, incognito?}
  GET  /api/images/file/{nombre}     sirve un PNG generado (solo nombres de 16 hex + .png)
En incógnito no se guarda nada en disco: la imagen vuelve como data URI.
"""
from __future__ import annotations

import asyncio
import base64
import logging

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.media import imagegen as ig

logger = logging.getLogger("andromeda.images")
router = APIRouter(prefix="/api/images", tags=["Images"])


def _folder():
    from app.routes.agent import _data_dir
    return _data_dir() / "generated"


class GenRequest(BaseModel):
    prompt: str = Field(..., max_length=5000)
    model: str | None = Field(None, max_length=200)
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    seed: int | None = None
    incognito: bool = False
    # 1.2: con `ratio` (y, si se quiere, el tema o la marca) el texto se convierte en un encargo con encuadre, luz, paleta y tamaño exactos
    ratio: float | None = Field(None, ge=0.2, le=5)
    theme: str | None = Field(None, max_length=40)
    brand: str | None = Field(None, max_length=40)
    space: str | None = Field(None, pattern="^(left|right|top|bottom)$")


def _brief(body: GenRequest) -> tuple[str, int, int]:
    from app.environments import design_system as D
    from app.environments.visual_brief import compile_brief
    from app.platform_support.paths import data_dir
    try:
        marca = D.BrandStore(data_dir()).get(body.brand) if body.brand else None
        b = compile_brief(body.prompt, style=D.resolve(body.theme or (marca or {}).get("theme") or D.DEFAULT_THEME, marca), ratio=body.ratio, space=body.space or "", long_side=max(body.width or 0, body.height or 0) or 1024)
    except (D.DesignSystemError, ValueError) as exc:
        raise ig.ImageGenError(str(exc)) from exc
    return b["prompt"], b["width"], b["height"]


async def _installed(request: Request) -> list[dict]:
    base = request.app.state.settings.ollama_base_url
    out = []
    try:
        async with httpx.AsyncClient(trust_env=False) as c:
            tags = (await c.get(f"{base}/api/tags", timeout=5.0)).json().get("models", [])
            nombres = [m.get("name") or m.get("model") for m in tags if (m.get("name") or m.get("model"))]

            async def _caps(name: str) -> list[str]:
                try:
                    show = await c.post(f"{base}/api/show", json={"model": name}, timeout=5.0)
                    return show.json().get("capabilities") or []
                except Exception:  # noqa: BLE001
                    return []
            # En paralelo (antes un /api/show por modelo, en serie): el orden de /api/tags se conserva.
            capacidades = await asyncio.gather(*(_caps(n) for n in nombres))
            out = [{"name": n, "capabilities": cp} for n, cp in zip(nombres, capacidades, strict=True)]
    except Exception:  # noqa: BLE001
        pass
    return out


@router.get("/models")
async def models(request: Request) -> JSONResponse:
    inst = await _installed(request)
    image = [m["name"] for m in inst if "image" in (m["capabilities"] or [])]
    return JSONResponse({"image_models": image, "suggested": ig.SUGGESTED,
                         "note": "Generación de imagen experimental de Ollama: necesita una versión y un modelo compatibles."})


@router.post("/generate")
async def generate(request: Request, body: GenRequest) -> JSONResponse:
    try:
        if body.ratio:
            body.prompt, body.width, body.height = await asyncio.to_thread(_brief, body)
        prompt, w, h, steps = ig.validate_params(body.prompt, body.width, body.height, body.steps)
    except ig.ImageGenError as exc:
        raise HTTPException(422, str(exc)) from exc
    model = (body.model or "").strip()
    if not model:
        inst = await _installed(request)
        cands = [m["name"] for m in inst if "image" in (m["capabilities"] or [])]
        if not cands:
            raise HTTPException(409, "No hay ningún modelo de imagen instalado. Descarga uno (p. ej. `ollama pull "
                                     f"{ig.SUGGESTED[0]}`) y vuelve a intentarlo.")
        model = sorted(cands)[0]
    base = request.app.state.settings.ollama_base_url
    t0 = ig.timed()
    try:
        async with httpx.AsyncClient(trust_env=False) as c:
            r = await c.post(f"{base}/api/generate", json=ig.build_request(model, prompt, w, h, steps, body.seed), timeout=600.0)
        data = r.json()
        raw = ig.decode_png(ig.extract_image_b64(data))
    except ig.ImageGenError as exc:
        raise HTTPException(502, str(exc)) from exc       # ImageGenError trae un mensaje NUESTRO y legible; la red de 5xx lo sanea
    except httpx.HTTPError as exc:
        raise HTTPException(503, "No se pudo contactar con Ollama.") from exc
    except ValueError as exc:
        raise HTTPException(502, "Respuesta no válida de Ollama.") from exc
    out = {"model": model, "width": w, "height": h, "seconds": round(ig.timed() - t0, 1), "prompt": prompt}
    if body.incognito:
        out["url"] = "data:image/png;base64," + base64.b64encode(raw).decode()
        out["saved"] = False
    else:
        name = ig.save_png(_folder(), raw)
        out["url"] = f"/api/images/file/{name}"
        out["saved"] = True
    return JSONResponse(out)


@router.get("/file/{name}")
async def file(name: str) -> Response:
    if not ig.NAME_RE.match(name):
        raise HTTPException(404, "no encontrada")
    p = _folder() / name
    if not p.is_file():
        raise HTTPException(404, "no encontrada")
    return Response(p.read_bytes(), media_type="image/png",
                    headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                             "Cache-Control": "private, max-age=86400"})
