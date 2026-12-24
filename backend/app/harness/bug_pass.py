"""bug_pass.py — pasada de fallos al terminar un turno de Andromeda Code: mira SOLO lo que se ha añadido y no usa el modelo.

Caza lo que un cambio deja roto sin que nadie lo vea: archivos que ya no se pueden interpretar, marcas de conflicto, trozos de código sustituidos por
«el resto igual», puntos de depuración olvidados y claves escritas en el código. Cada hallazgo señala archivo y línea. Es determinista: el mismo
cambio da siempre el mismo resultado, y sin hallazgos no significa que el cambio sea correcto (para eso están las pruebas y el revisor).
"""
from __future__ import annotations

import ast
import json
import re
import tomllib
import warnings
from collections.abc import Callable
from pathlib import Path

MAX_FILE = 1 << 20
MAX_FINDINGS = 40
_KEYS = ("clave_api", "clave_privada", "jwt")          # las formas inequívocas: `token = leer()` no es una clave
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
_CODE = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".go", ".rs", ".c", ".h", ".cpp", ".cs", ".php", ".rb", ".swift", ".kt", ".css", ".html", ".vue", ".svelte", ".sh")
_JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
_CONFLICT = re.compile(r"^(?:<{7} |>{7} |={7}$)")
# «// ... resto del código igual», «# ... existing code ...»: el modelo recortó y el archivo se quedó sin esa parte
_ELIDED = re.compile(r"^\s*(?://|#|/\*|<!--|\{/\*)\s*(?:\.{3}|…)\s*(?:\(?(?:el )?(?:resto|existing|rest of|remaining|previous|same as|unchanged|código (?:existente|anterior)|sin cambios|other))", re.I)
_DEBUG = {".py": re.compile(r"^\s*(?:breakpoint\(\)|import pdb\b|pdb\.set_trace\(\))"), **{e: re.compile(r"^\s*debugger\s*;?\s*$") for e in _JS}}


def added_lines(diff: str) -> list[tuple[int, str]]:
    """(línea en el archivo nuevo, texto) de lo que añade un diff unificado."""
    out, n = [], 0
    for line in diff.splitlines():
        if (m := _HUNK.match(line)):
            n = int(m.group(1))
        elif n and line.startswith("+"):
            out.append((n, line[1:]))
            n += 1
        elif n and not line.startswith(("-", "\\")):
            n += 1
    return out


def _broken(path: str, text: str) -> tuple[int, str] | None:
    low = path.lower()
    try:
        if low.endswith((".py", ".pyi")):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(text)
        elif low.endswith(".json") and not re.search(r"(?:^|/)(?:tsconfig|jsconfig|\.vscode/)", low):       # esos admiten comentarios
            json.loads(text)
        elif low.endswith(".toml"):
            tomllib.loads(text)
        elif low.endswith((".yaml", ".yml")):
            import yaml
            for _ in yaml.parse(text, Loader=yaml.SafeLoader):
                pass
    except SyntaxError as exc:
        return exc.lineno or 0, str(exc.msg)
    except json.JSONDecodeError as exc:
        return exc.lineno, exc.msg
    except (ValueError, RecursionError) as exc:
        return 0, str(exc)[:200]
    except Exception as exc:                                      # noqa: BLE001 — yaml.YAMLError sin importarlo arriba
        mark = getattr(exc, "problem_mark", None)
        return (mark.line + 1 if mark else 0), str(getattr(exc, "problem", None) or exc)[:200]
    return None


def scan(changes: list[tuple[str, str]], read: Callable[[str], str | None]) -> list[dict]:
    """`changes`: (archivo, diff del turno). `read`: contenido actual, o None si ya no existe."""
    from app.security.redact import find
    out: list[dict] = []

    def add(path: str, line: int, severity: str, title: str, detail: str) -> None:
        out.append({"file": path, "line": line, "severity": severity, "title": title, "detail": detail})

    for path, diff in changes:
        text = read(path)
        if text is None or len(text) > MAX_FILE:
            continue
        ext = Path(path).suffix.lower()
        new = added_lines(diff)
        conflict = [n for n, t in new if _CONFLICT.match(t)]
        if len(conflict) >= 2:
            add(path, conflict[0], "high", "Hay marcas de conflicto sin resolver", "El archivo conserva las marcas <<<<<<< y >>>>>>>. Quédate con una versión y bórralas.")
        elif (bad := _broken(path, text)) is not None:
            add(path, bad[0], "high", "El archivo no se puede interpretar", f"{bad[1]}. Tal como está, fallará al cargarse.")
        if ext in _CODE:
            for n, t in new:
                if _ELIDED.match(t):
                    add(path, n, "high", "Falta código: se dejó una marca en su lugar", f"«{t.strip()[:120]}» sustituye a una parte que no está escrita. Escríbela entera.")
                elif ext in _DEBUG and _DEBUG[ext].match(t):
                    add(path, n, "medium", "Punto de depuración olvidado", f"«{t.strip()[:80]}» detendrá la ejecución.")
        for n, t in new:
            if any(f.kind in _KEYS for f in find(t)):
                add(path, n, "high", "Parece una clave escrita en el código", "Muévela a una variable de entorno y cámbiala si es real.")
        if len(out) >= MAX_FINDINGS:
            break
    return out[:MAX_FINDINGS]


def report(findings: list[dict]) -> dict:
    n = len(findings)
    return {"summary": "Sin fallos evidentes en lo que ha cambiado." if not n else f"{n} fallo{'s' if n > 1 else ''} evidente{'s' if n > 1 else ''} en lo que ha cambiado.",
            "findings": findings}


def workspace_reader(root: Path) -> Callable[[str], str | None]:
    from app.core.workspace import WorkspaceError, _resolve_inside

    def read(rel: str) -> str | None:
        try:
            p = _resolve_inside(root, rel)
            return p.read_text(encoding="utf-8") if p.is_file() and p.stat().st_size <= MAX_FILE else None
        except (WorkspaceError, OSError, UnicodeDecodeError):
            return None
    return read
