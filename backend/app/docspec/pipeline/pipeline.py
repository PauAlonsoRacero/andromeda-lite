"""core/docgen/pipeline.py — especificar → construir → validar (P26). El modelo recibe el esquema (format=schema), su
salida se valida; un fallo devuelve el error EXACTO y permite UN reintento; después render + validación del archivo."""
from __future__ import annotations

import json
from pathlib import Path

from app.docspec.pipeline import render, schemas

SCHEMA_FOR = {".docx": schemas.DOC_SPEC, ".pdf": schemas.DOC_SPEC, ".xlsx": schemas.SHEET_SPEC, ".pptx": schemas.SLIDE_SPEC}


def _parse(raw: str):
    try:
        return json.loads((raw or "").strip().removeprefix("```json").removesuffix("```").strip()), None
    except ValueError as exc:
        return None, f"JSON inválido: {exc}"


async def generate(model, brief: str, out_path: Path, *, base_dir: Path | None = None) -> dict:
    """`model(messages, options)` → {"content": str}. Devuelve {ok, path, spec, errors, intentos, problemas}."""
    ext = Path(out_path).suffix.lower()
    schema = SCHEMA_FOR.get(ext)
    if schema is None:
        raise ValueError(f"formato no soportado: {ext}")
    msgs = [{"role": "system", "content": "Devuelve SOLO un JSON que cumpla exactamente este esquema:\n" + json.dumps(schema, ensure_ascii=False)},
            {"role": "user", "content": brief}]
    errores: list[str] = []
    spec = None
    for intento in (1, 2):
        r = await model(msgs, {"format": schema, "temperature": 0.2})
        spec, err = _parse(r.get("content", "") if isinstance(r, dict) else getattr(r, "content", ""))
        errores = [err] if err else schemas.validate(spec, schema)
        if not errores:
            break
        if intento == 1:                                        # UN reintento con el error exacto
            msgs += [{"role": "assistant", "content": r.get("content", "") if isinstance(r, dict) else ""},
                     {"role": "user", "content": "El JSON no es válido:\n- " + "\n- ".join(errores[:15]) + "\nCorrígelo y devuelve el JSON completo."}]
    if errores:
        return {"ok": False, "path": None, "spec": spec, "errors": errores, "intentos": 2, "problemas": []}
    render.RENDERERS[ext](spec, Path(out_path), **({"base_dir": base_dir} if ext == ".docx" else {}))
    from app.docspec.pipeline.validate import validate_output
    return {"ok": True, "path": str(out_path), "spec": spec, "errors": [], "intentos": intento,
            "problemas": validate_output(Path(out_path))}


def from_markdown(path: Path, md: str) -> list[str]:
    """Compatibilidad con `andromeda:write`: Markdown → spec → render → validación. Devuelve los problemas."""
    from app.docspec.pipeline import from_markdown as fm
    from app.docspec.pipeline.validate import validate_output
    ext = Path(path).suffix.lower()
    if ext in (".docx", ".pdf"):
        spec = fm.to_docspec(md, Path(path).stem.replace("_", " ").replace("-", " "))
        if ext == ".pdf":
            spec["page_numbers"] = False                      # el texto extraído debe ser exactamente el del modelo
    elif ext == ".xlsx":
        spec = fm.to_sheetspec(md)
    else:
        raise ValueError(ext)
    errs = schemas.validate(spec, SCHEMA_FOR[ext])
    if errs:
        raise ValueError("; ".join(errs[:5]))
    render.RENDERERS[ext](spec, Path(path))
    return validate_output(Path(path))
