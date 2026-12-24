"""plugin_smoke.py — prueba de humo de un plugin `strict` (1.2): ¿funciona de verdad en este equipo?

`run(plugin)` → {ok, plugin, checks: [{type, id, status, detail}]}, con status ok | fail | omitted.
Siempre se comprueba lo que el plugin declara: permisos exactos, skills que cargan sin errores del linter, herramientas, conectores
del catálogo y perfiles CLI. Después, las pruebas de `smoke_test`:
  {document: docx}                 genera un documento mínimo con el generador real y lo vuelve a abrir
  {activates: skill, prompt: «…»}  el selector real elige esa skill con esa frase, entre las del propio plugin
No usa la red ni un modelo, no arranca conectores y no escribe fuera de una carpeta temporal. Un programa que no está instalado se
marca «omitted» y no hace fallar la prueba: el plugin sirve igual y la interfaz ya ofrece instalarlo.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

_ESPECIFICACIONES = {
    "docx": {"title": "Prueba", "blocks": [{"type": "heading", "level": 1, "text": "Apartado"}, {"type": "table", "header": ["A", "B"], "rows": [["x", 1]]}]},
    "xlsx": {"sheets": [{"name": "Prueba", "header": ["A", "B"], "rows": [["x", 1], ["Total", {"formula": "=SUM(B2:B2)"}]]}]},
    "pptx": {"title": "Prueba", "slides": [{"layout": "title", "title": "Portada"}, {"layout": "bullets", "title": "Puntos", "bullets": ["Uno"]}]},
}


def _document(ext: str) -> str | None:
    from app.docspec.pipeline.render import RENDERERS
    from app.docspec.pipeline.validate import validate_output
    with tempfile.TemporaryDirectory(prefix="smoke-") as tmp:
        f = Path(tmp) / f"prueba.{ext}"
        RENDERERS[f".{ext}"](_ESPECIFICACIONES[ext], f)
        return "; ".join(validate_output(f)) or None


def _activates(plugin_dir: Path, skill: str, prompt: str) -> str | None:
    from app.skills.loader import SkillRegistry
    with tempfile.TemporaryDirectory(prefix="smoke-") as vacia:
        reg = SkillRegistry(vacia, defer=True)
        reg.candidates = frozenset(p.name for p in (plugin_dir / "skills").iterdir())      # aquí se prueba la elección, no el gate con modelo
        reg.set_extra_dirs([(plugin_dir / "skills", plugin_dir.name)])
        elegidas = [s.id for s in reg.match(prompt, k=1)]
    return None if elegidas == [skill] else f"se activó {elegidas[0] if elegidas else 'ninguna skill'}"


def run(plugin: dict, config_dir: Path | None = None) -> dict:
    from app.execution.cli_runner import which
    from app.platform_support.fastyaml import safe_load
    from app.skills import lint
    from app.skills.plugin_spec import strict_problems, verify_permissions
    d = Path(plugin["dir"])
    config = Path(config_dir) if config_dir else d.parent.parent
    checks: list[dict] = []

    def comprobar(tipo: str, ident: str, fn) -> None:
        try:
            mal = fn()
        except Exception as exc:                               # noqa: BLE001 — cualquier fallo de la prueba es un fallo del plugin
            mal = f"{type(exc).__name__}: {str(exc)[:200]}"
        checks.append({"type": tipo, "id": ident, "status": "fail" if mal else "ok", "detail": mal or ""})

    try:
        data = safe_load((d / "plugin.yaml").read_text(encoding="utf-8")) or {}
    except Exception as exc:                                   # noqa: BLE001
        data = None
        checks.append({"type": "manifest", "id": "plugin.yaml", "status": "fail", "detail": str(exc)[:200]})
    if isinstance(data, dict):
        comprobar("manifest", "plugin.yaml", lambda: "; ".join(strict_problems(d, data) + verify_permissions(d, data, config)))
        for s in plugin.get("skills") or []:
            comprobar("skill", s, lambda s=s: "; ".join(str(f) for f in lint.lint_folder(d / "skills" / s) if f.level == "error"))
        for c in data.get("cli") or []:
            if not which(str(c)):
                checks.append({"type": "cli", "id": str(c), "status": "omitted", "detail": "no está instalado en este equipo"})
        for x in data.get("smoke_test") or []:
            if isinstance(x, dict) and x.get("document") in _ESPECIFICACIONES:
                comprobar("document", x["document"], lambda x=x: _document(x["document"]))
            elif isinstance(x, dict) and "activates" in x:
                comprobar("activates", str(x["activates"]), lambda x=x: _activates(d, str(x["activates"]), str(x.get("prompt") or "")))
    return {"ok": all(c["status"] != "fail" for c in checks), "plugin": plugin["id"], "checks": checks}
