#!/usr/bin/env python3
"""Comprueba los imports recíprocos de paquetes y la dirección de las cinco capas.

Los alias de compatibilidad que delegan el módulo entero mediante sys.modules
se resuelven a su implementación. Los imports que apuntan a esos alias siguen
formando parte del grafo y se atribuyen al paquete que proporciona el código.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYERS = {
    "routes": 0,
    "control_plane": 1,
    "harness": 2,
    "execution": 3,
    "providers": 3,
    "data": 3,
    "environments": 3,
    "vision": 3,
}


def module_name(app: Path, source: Path) -> str:
    pieces = source.relative_to(app).with_suffix("").parts
    if pieces[-1] == "__init__":
        pieces = pieces[:-1]
    return ".".join(("app", *pieces))


def imports(node: ast.AST, package: str, modules: set[str]) -> set[str]:
    if isinstance(node, ast.Import):
        return {entry.name for entry in node.names} & modules
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
        name = node.args[0].value
        if isinstance(name, str) and name in modules:
            func = node.func
            if (isinstance(func, ast.Name) and func.id in {"__import__", "import_module"}
                    or isinstance(func, ast.Attribute) and func.attr == "import_module"):
                return {name}
    if not isinstance(node, ast.ImportFrom):
        return set()
    parts = package.split(".")
    relative = parts[:len(parts) - node.level + 1] if node.level else []
    parent = ".".join(relative + ([node.module] if node.module else []))
    result = set()
    for entry in node.names:
        member = f"{parent}.{entry.name}"
        if member in modules:
            result.add(member)
        elif parent in modules:
            result.add(parent)
    return result


def compatibility_target(tree: ast.Module, package: str, modules: set[str]) -> str | None:
    body = tree.body[1:] if ast.get_docstring(tree, clean=False) is not None else tree.body
    if len(body) != 3:
        return None
    stdlib, redirect, binding = body
    if not isinstance(stdlib, ast.Import) or [(item.name, item.asname) for item in stdlib.names] != [("sys", None)]:
        return None
    if not isinstance(redirect, ast.ImportFrom) or len(redirect.names) != 1 or redirect.names[0].asname != "_implementation":
        return None
    expected = ast.parse("sys.modules[__name__] = _implementation").body[0]
    if ast.dump(binding) != ast.dump(expected):
        return None
    targets = imports(redirect, package, modules)
    return next(iter(targets)) if len(targets) == 1 else None


def analyze(root: Path) -> tuple[dict, list[str], dict[str, str]]:
    app = root / "backend" / "app"
    paths = {module_name(app, path): path for path in sorted(app.rglob("*.py"))}
    trees = {name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for name, path in paths.items()}
    packages = {name: name if path.name == "__init__.py" else name.rpartition(".")[0] for name, path in paths.items()}
    modules = set(paths)
    aliases = {}
    for name, tree in trees.items():
        target = compatibility_target(tree, packages[name], modules)
        if target is not None:
            aliases[name] = target

    def canonical(name: str) -> str:
        seen = set()
        while name in aliases:
            if name in seen:
                raise ValueError(f"ciclo de alias de compatibilidad: {name}")
            seen.add(name)
            name = aliases[name]
        return name

    # Se comprueban también los alias que nadie importa actualmente.
    for name in aliases:
        canonical(name)

    domains = {path.name for path in app.iterdir() if path.is_dir() and not path.name.startswith("_")}
    graph = defaultdict(set)
    violations = []
    for source, tree in trees.items():
        if source == "app" or source in aliases:
            continue
        origin = source.split(".")[1]
        for node in ast.walk(tree):
            for reference in imports(node, packages[source], modules):
                target = canonical(reference)
                if target == "app":
                    continue
                destination = target.split(".")[1]
                if origin == destination:
                    continue
                if origin in domains and destination in domains:
                    graph[origin, destination].add((source, target))
                if origin in LAYERS and destination in LAYERS and LAYERS[origin] > LAYERS[destination]:
                    violations.append(f"{paths[source].relative_to(root)}:{node.lineno} -> {target}")

    reciprocal = {
        (left, right): (graph[left, right], graph[right, left])
        for left, right in sorted(graph)
        if left < right and (right, left) in graph
    }
    return reciprocal, sorted(set(violations)), aliases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    reciprocal, violations, aliases = analyze(args.root.resolve())
    for (left, right), edges in reciprocal.items():
        print(f"{left} ↔ {right}")
        for direction in edges:
            for origin, target in sorted(direction):
                print(f"  {origin} -> {target}")
    for violation in violations:
        print(violation)
    print(f"{len(reciprocal)} pares recíprocos, {len(violations)} saltos inversos entre capas, {len(aliases)} alias resueltos")
    return int(bool(reciprocal or violations))


if __name__ == "__main__":
    raise SystemExit(main())
