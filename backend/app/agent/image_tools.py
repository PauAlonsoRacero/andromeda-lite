"""image_tools.py — `generate_image(prompt, size, seed)` (maestro 1.2 §9.5). Solo se registra si el generador está listo."""
from __future__ import annotations

from app.execution.tools import Tool, ToolContext, ToolError, _obj, _str, note_output, note_step
from app.media.image_gen import ImageBackend, ImageError

WAIT_S = 1800


def _generate(ctx: ToolContext, a: dict) -> str:
    be: ImageBackend | None = ctx.extra.get("image_backend")
    if be is None:
        raise ToolError("la generación de imágenes no está configurada")
    try:
        job = be.submit(a.get("prompt", ""), a.get("size") or None, a.get("seed"), a.get("steps"), root=ctx.workspace.root)
    except ImageError as exc:
        raise ToolError(str(exc)) from exc
    job = be.wait(job.id, timeout=ctx.extra.get("image_wait_s", WAIT_S))
    if job.status == "done":
        note_step(images=[job.out])
        destino = ctx.workspace.root / job.out
        note_output(ctx, job.out, destino.stat().st_size if destino.is_file() else 0)
        return (f"Imagen generada: {job.out} (semilla {job.seed}, {job.w}×{job.h}). Está marcada como generada por IA; "
                f"los datos para repetirla están en {job.out[:-4]}.json.")
    if job.status == "cancelled":
        raise ToolError("la generación se canceló")
    if job.status in ("queued", "running"):
        raise ToolError(f"sigue en curso (trabajo {job.id}); consulta la cola de imágenes más tarde")
    raise ToolError(job.error or "la generación falló")


def register_image_tools(reg) -> None:
    reg.register(Tool("generate_image",
                      "Genera una imagen con un modelo local y la guarda en outputs/ del proyecto. Tarda (segundos a minutos) y usa la GPU; "
                      "úsala solo si el usuario pide una imagen nueva. size como «512x512» (múltiplo de 8). Ej.: generate_image prompt=\"un faro al amanecer, óleo\".",
                      _obj({"prompt": _str("Descripción de la imagen"), "size": _str("Tamaño, p. ej. 512x512"),
                            "seed": {"type": "integer", "description": "Semilla opcional para repetir un resultado"}}, ["prompt"]),
                      _generate, read_only=False, category="files"))
