"""kinds — los tipos de artefacto. Cada uno define: validar (rechaza, no «arregla» en silencio), plantillas, expansión de operaciones
propias del tipo a operaciones `set/add/remove`, y exportación VERIFICADA (el archivo generado se reabre antes de devolverlo)."""
from __future__ import annotations

import threading
from pathlib import Path


class ExportError(ValueError):
    pass


class Kind:
    name = ""
    label = ""
    formats: tuple[str, ...] = ()
    format_notes: dict[str, str] = {}   # condición con la que un formato SÍ sirve (p. ej. design: png/pdf solo con artboards con capas); se anuncia al agente y a la UI
    templates: dict[str, dict] = {}
    empty_template = "empty"            # con la que se abre un entorno: sin nada dentro
    ops_doc: str = ""        # ART2-004: operaciones propias del tipo para la descripción de `artifact_patch` (vacío: la de `OPS_DOC` o genérica)
    create_doc: str = ""     # ART2-004: cómo crear con parámetros propios (markdown, outline…) para `artifact_create`

    def content_from_args(self, args: dict) -> dict | None:
        """ART2-004: un tipo nuevo puede construir su contenido a partir de los argumentos de `artifact_create` sin tocar tools.py."""
        return None

    def template(self, name: str | None) -> dict:
        import copy
        if not self.templates:
            raise ValueError("este tipo no tiene plantillas")
        key = name if name in self.templates else next(iter(self.templates))
        return copy.deepcopy(self.templates[key])

    def empty(self) -> dict:
        return self.template(self.empty_template)

    def prepare(self, content):
        """Completa lo que el SERVIDOR genera (p. ej. el SVG de un lienzo con capas) al crear, antes de validar."""
        return content

    def validate(self, content) -> dict:
        raise NotImplementedError

    def expand_ops(self, content: dict, ops: list[dict]) -> list[dict]:
        return ops

    def export(self, art: dict, fmt: str, directory: Path) -> tuple[bytes, str, str]:
        raise NotImplementedError

    def _check_fmt(self, fmt: str) -> None:
        if fmt not in self.formats:
            raise ExportError(f"formato «{fmt}» no disponible para {self.label} (usa: {', '.join(self.formats)})")


def safe_name(title: str, ext: str) -> str:
    import re
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", (title or "artefacto").strip()).strip("-.")[:60] or "artefacto"
    return f"{base}.{ext}"


_REG: dict[str, Kind] = {}
_LOADED = False
_LOAD_LOCK = threading.RLock()


def register(k: Kind) -> None:
    _REG[k.name] = k


def get(name: str) -> Kind:
    _load()
    if name not in _REG:
        raise ValueError(f"tipo de artefacto desconocido «{name}» (hay: {', '.join(_REG)})")
    return _REG[name]


def all_kinds() -> list[Kind]:
    _load()
    return list(_REG.values())


# ── ART2-004: descripciones de las herramientas del agente GENERADAS desde el registro (un tipo nuevo aparece sin editar textos) ──
OPS_DOC = {"docs": "set/add/remove sobre /blocks/N/…",
           "slides": "move_slide {from,to}; set/add/remove sobre /slides/N/…",
           "sheet": "cell_set {ref:'B2',value}; range_fill {range:'A1:C3',value}",
           "design": "edit_element {artboard,path:[índices],changes:{text,style,attrs}}; set sobre /tokens/…",
           "whiteboard": "flow {items:[textos],direction}; connect {from,to}",
           "data": "set/add/remove sobre /widgets/N/…"}
CREATE_DOC = {"docs": "markdown", "slides": "outline [{title,bullets,notes}]", "whiteboard": "ideas [textos] (flujo)"}


def ops_doc_of(k: Kind) -> str:
    from app.artifacts.contract import DOC
    return "; ".join(x for x in (k.ops_doc or OPS_DOC.get(k.name, ""), DOC.get(k.name, "")) if x)


def create_doc_of(k: Kind) -> str:
    return k.create_doc or CREATE_DOC.get(k.name, "")


def all_formats() -> list[str]:
    """Unión ordenada (por primera aparición) de los formatos de exportación de todos los tipos."""
    out: list[str] = []
    for k in all_kinds():
        for f in k.formats:
            if f not in out:
                out.append(f)
    return out


def _load() -> None:
    global _LOADED
    if _LOADED:
        return
    with _LOAD_LOCK:                              # dos peticiones a la vez al arrancar: la segunda espera a que estén TODOS registrados
        from app.artifacts.kinds import board, data, design, docs, page, sheet, slides  # noqa: F401  (se registran al importarse)
        _LOADED = True
