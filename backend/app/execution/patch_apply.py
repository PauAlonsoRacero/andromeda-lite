"""patch_apply.py — HAR-A02: aplicar un diff unificado a UN archivo con el aplicador tolerante de edit_apply.

Cada bloque `@@` se convierte en un par (buscar = contexto + líneas «-», reemplazar = contexto + líneas «+») y se aplica con
`apply_edit`: perdona espacios, sangría y fin de línea, pero NUNCA adivina entre varias coincidencias ni ignora un bloque que no
encaja. Todo o nada: si un bloque falla, el archivo no cambia. Los números de línea de `@@ -a,b +c,d @@` no se usan para colocar
el bloque (los modelos pequeños los cuentan mal); manda el texto de contexto.

Fuera de alcance a propósito (para no abrir otra vía de permisos): crear o borrar archivos (`/dev/null`) y parches de varios
archivos. Para eso están write_file y delete, y un parche por archivo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.execution.edit_apply import EditError, EditResult, apply_edit

MAX_PATCH_CHARS = 200_000
MAX_HUNKS = 200

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")
_IGNORAR = ("diff --git ", "index ", "new file mode", "deleted file mode", "similarity index", "rename from", "rename to",
            "old mode", "new mode")


class PatchError(EditError):
    """Parche mal formado o que no encaja. El mensaje dice qué corregir."""


@dataclass
class PatchResult:
    text: str
    hunks: int
    strategies: list[str] = field(default_factory=list)

    @property
    def tolerant(self) -> bool:
        return any(s != "exact" for s in self.strategies)


def _ruta_cabecera(linea: str) -> str:
    ruta = linea[4:].split("\t", 1)[0].strip()
    if ruta.startswith(("a/", "b/")):
        ruta = ruta[2:]
    return ruta


def _norm_ruta(ruta: str) -> str:
    return ruta.replace("\\", "/").lstrip("./").strip("/")


def parse_hunks(patch: str, path: str) -> list[tuple[str, str]]:
    """Devuelve los pares (buscar, reemplazar) del parche, en orden. Lanza PatchError con el motivo si no se puede."""
    if not isinstance(patch, str) or not patch.strip():
        raise PatchError("«patch» está vacío: pasa un diff unificado con bloques @@ y líneas « », «-», «+»")
    if len(patch) > MAX_PATCH_CHARS:
        raise PatchError(f"el parche es demasiado grande ({len(patch)} caracteres, máximo {MAX_PATCH_CHARS}): divídelo en varios")
    destino = _norm_ruta(path)
    cabeceras: set[str] = set()
    bloques: list[list[str]] = []
    actual: list[str] | None = None
    lineas = patch.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lineas):
        linea = lineas[i]
        siguiente = lineas[i + 1] if i + 1 < len(lineas) else ""
        if linea.startswith("--- ") and siguiente.startswith("+++ "):      # par de cabeceras: «--- » suelto es una línea quitada
            for cab in (linea, siguiente):
                ruta = _ruta_cabecera(cab)
                if ruta == "/dev/null":
                    raise PatchError("apply_patch solo modifica archivos que ya existen: para crear usa write_file y para borrar delete")
                cabeceras.add(_norm_ruta(ruta))
            actual = None
            i += 2
            continue
        i += 1
        if linea.startswith(_IGNORAR) or linea.startswith("\\"):        # «\ No newline at end of file» y metadatos de git
            continue
        if _HUNK.match(linea) or linea.startswith("@@"):
            actual = []
            bloques.append(actual)
            continue
        if actual is None:
            if linea[:1] in ("+", "-", " ") and linea.strip():        # bloque sin cabecera @@ (los modelos la omiten a veces)
                actual = []
                bloques.append(actual)
            elif not linea.strip():
                continue
            else:
                raise PatchError(f"línea no reconocida fuera de un bloque: {linea[:80]!r}. Cada línea del bloque empieza por "
                                 "espacio (sin cambios), «-» (se quita) o «+» (se añade)")
        actual.append(linea)
    if len(cabeceras) > 1:
        raise PatchError(f"el parche toca varios archivos ({', '.join(sorted(cabeceras))}): manda un parche por archivo")
    if cabeceras and destino not in cabeceras:
        raise PatchError(f"el parche es para «{next(iter(cabeceras))}», no para «{path}»")
    bloques = [b for b in bloques if any(x[:1] in ("+", "-") for x in b)]
    if not bloques:
        raise PatchError("el parche no tiene ninguna línea «-» ni «+»: no hay nada que cambiar")
    if len(bloques) > MAX_HUNKS:
        raise PatchError(f"demasiados bloques ({len(bloques)}, máximo {MAX_HUNKS}): divídelo en varios parches")
    pares = []
    for n, bloque in enumerate(bloques, 1):
        while bloque and not bloque[-1].strip():                     # líneas vacías al final del bloque: separadores, no contexto
            bloque.pop()
        viejo, nuevo = [], []
        for x in bloque:
            marca, resto = (x[:1], x[1:]) if x[:1] in ("+", "-", " ") else (" ", x)   # línea vacía sin espacio = contexto vacío
            if marca in (" ", "-"):
                viejo.append(resto)
            if marca in (" ", "+"):
                nuevo.append(resto)
        if not any(v.strip() for v in viejo):
            raise PatchError(f"el bloque {n} no tiene líneas de contexto ni líneas «-»: no sé dónde ponerlo. Incluye 2–3 líneas "
                             "sin cambiar (con un espacio delante) alrededor de lo que añades")
        pares.append(("\n".join(viejo), "\n".join(nuevo)))
    return pares


def apply_patch(text: str, patch: str, path: str) -> PatchResult:
    """Aplica todos los bloques en orden sobre `text`. Todo o nada: el primer bloque que no encaja aborta sin devolver nada."""
    pares = parse_hunks(patch, path)
    actual = text
    estrategias = []
    for n, (buscar, reemplazar) in enumerate(pares, 1):
        if buscar == reemplazar:
            continue
        try:
            r: EditResult = apply_edit(actual, buscar, reemplazar)
        except EditError as exc:
            raise PatchError(f"el bloque {n} de {len(pares)} no se pudo aplicar (no se ha cambiado nada): {exc}") from exc
        actual = r.text
        estrategias.append(r.strategy)
    if not estrategias:
        raise PatchError("los bloques no cambian nada (las líneas «-» y «+» son iguales)")
    return PatchResult(actual, len(estrategias), estrategias)
