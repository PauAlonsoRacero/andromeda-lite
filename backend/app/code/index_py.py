"""index_py.py — extractor estructural de Python con `ast` (IX-02). Determinista, sin dependencias.

Decisión (IX-02): `tree_sitter` NO está instalado ni declarado en el proyecto y no se añaden dependencias; se usa `ast` para Python y un
extractor por expresiones regulares para JS/TS (index_js.py). Ambos devuelven el mismo `Parsed` (index_store), así que enchufar tree-sitter
después es sustituir `parse()` por lenguaje en `index_store.PARSERS` sin tocar el almacén, la resolución ni las herramientas.
"""
from __future__ import annotations

import ast
import builtins

from app.code.index_store import Imp, Parsed, Ref, Sym

_BUILTINS = frozenset(dir(builtins))
_MAX_SIG = 160


def _sig_def(n: ast.AST) -> str:
    try:
        pre = "async def" if isinstance(n, ast.AsyncFunctionDef) else "def"
        s = f"{pre} {n.name}({ast.unparse(n.args)})"
        if n.returns is not None:
            s += f" -> {ast.unparse(n.returns)}"
        return s[:_MAX_SIG]
    except Exception:                                   # noqa: BLE001  — firma ilegible: nombre a secas
        return f"def {getattr(n, 'name', '?')}(...)"


def _sig_class(n: ast.ClassDef) -> str:
    try:
        bases = ", ".join(ast.unparse(b) for b in n.bases)
    except Exception:                                   # noqa: BLE001
        bases = ""
    return (f"class {n.name}({bases})" if bases else f"class {n.name}")[:_MAX_SIG]


def _chain(n: ast.AST) -> str:
    """'a.b.c' para cadenas de Name/Attribute; '?' si el receptor es otra cosa (llamada, subíndice…)."""
    partes: list[str] = []
    while isinstance(n, ast.Attribute):
        partes.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        partes.append(n.id)
        return ".".join(reversed(partes))
    return "?"


def _locals_of(fn: ast.AST) -> set[str]:
    """Nombres locales de una función (parámetros + asignaciones): no son referencias a símbolos del proyecto.
    CTX-15D-4: un `import`/`from … import` DENTRO de la función NO crea un local opaco: enlaza a un símbolo (del proyecto o externo) y
    sus llamadas se registran como referencias; la resolución las trata igual que las importaciones del módulo (por enlace del archivo).
    Antes se descartaban y `llamadores` perdía todos los imports tardíos (patrón muy usado en este proyecto)."""
    out: set[str] = set()
    a = fn.args
    for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg]:
        if x is not None:
            out.add(x.arg)
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
    return out


class _V:
    def __init__(self) -> None:
        self.syms: list[Sym] = []
        self.refs: list[Ref] = []
        self.imps: list[Imp] = []

    def expr(self, n: ast.AST, encl: str, locs: frozenset) -> None:
        """Recorre una expresión/sentencia recogiendo llamadas y referencias. Las definiciones anidadas las trata `body`."""
        stack = [n]
        while stack:
            x = stack.pop()
            if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.body([x], encl, locs, in_class=False, top=False)
                continue
            if isinstance(x, (ast.Import, ast.ImportFrom)):
                self.imp(x)
                continue
            if isinstance(x, ast.Call):
                f = x.func
                if isinstance(f, ast.Name):
                    if f.id not in locs and f.id not in _BUILTINS:
                        self.refs.append(Ref(f.id, f.lineno, "call", encl, ""))
                elif isinstance(f, ast.Attribute):
                    self.refs.append(Ref(f.attr, f.lineno, "call", encl, _chain(f.value)))
                    stack.append(f.value)
                else:
                    stack.append(f)
                stack.extend(reversed(x.args))
                stack.extend(reversed([k.value for k in x.keywords]))
                continue
            if isinstance(x, ast.Attribute):
                if isinstance(x.ctx, ast.Load):
                    self.refs.append(Ref(x.attr, x.lineno, "ref", encl, _chain(x.value)))
                stack.append(x.value)
                continue
            if isinstance(x, ast.Name):
                if isinstance(x.ctx, ast.Load) and x.id not in locs and x.id not in _BUILTINS:
                    self.refs.append(Ref(x.id, x.lineno, "ref", encl, ""))
                continue
            stack.extend(reversed(list(ast.iter_child_nodes(x))))

    def imp(self, n: ast.AST) -> None:
        if isinstance(n, ast.Import):
            for al in n.names:
                self.imps.append(Imp(n.lineno, al.name, "", al.asname or ""))
        else:
            mod = "." * (n.level or 0) + (n.module or "")
            for al in n.names:
                self.imps.append(Imp(n.lineno, mod, al.name, al.asname or ""))

    def body(self, nodes, encl: str, locs: frozenset, *, in_class: bool, top: bool) -> None:
        for n in nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{encl}.{n.name}" if encl else n.name
                ini = min([n.lineno] + [d.lineno for d in n.decorator_list])
                self.syms.append(Sym(n.name, qual, "method" if in_class else "function", ini, n.end_lineno or n.lineno,
                                     _sig_def(n), encl))
                for d in n.decorator_list:
                    self.expr(d, encl, locs)
                for d in [*n.args.defaults, *[k for k in n.args.kw_defaults if k is not None]]:
                    self.expr(d, encl, locs)
                for x in [*n.args.args, *n.args.kwonlyargs, *n.args.posonlyargs]:
                    if x.annotation is not None:
                        self.expr(x.annotation, encl, locs)
                if n.returns is not None:
                    self.expr(n.returns, encl, locs)
                self.body(n.body, qual, frozenset(_locals_of(n)), in_class=False, top=False)
            elif isinstance(n, ast.ClassDef):
                qual = f"{encl}.{n.name}" if encl else n.name
                ini = min([n.lineno] + [d.lineno for d in n.decorator_list])
                self.syms.append(Sym(n.name, qual, "class", ini, n.end_lineno or n.lineno, _sig_class(n), encl))
                for d in [*n.decorator_list, *n.bases, *[k.value for k in n.keywords]]:
                    self.expr(d, encl, locs)
                self.body(n.body, qual, frozenset(), in_class=True, top=False)
            else:
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and (top or in_class):
                    tg = n.targets if isinstance(n, ast.Assign) else [n.target]
                    for t in tg:
                        if isinstance(t, ast.Name):
                            qual = f"{encl}.{t.id}" if encl else t.id
                            self.syms.append(Sym(t.id, qual, "variable", n.lineno, n.end_lineno or n.lineno,
                                                 f"{t.id} = …"[:_MAX_SIG], encl))
                self.expr(n, encl, locs)


def parse(text: str, path: str = "") -> Parsed:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return Parsed("python", [], [], [], f"SyntaxError línea {exc.lineno}: {exc.msg}")
    except (ValueError, RecursionError, MemoryError) as exc:
        return Parsed("python", [], [], [], f"{type(exc).__name__}: {str(exc)[:80]}")
    v = _V()
    try:
        v.body(tree.body, "", frozenset(), in_class=False, top=True)
    except RecursionError:
        return Parsed("python", [], [], [], "RecursionError: árbol demasiado profundo")
    return Parsed("python", v.syms, v.refs, v.imps, None)
