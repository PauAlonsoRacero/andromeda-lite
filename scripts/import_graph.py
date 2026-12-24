#!/usr/bin/env python3
"""Comprueba los imports recíprocos de paquetes, la dirección de las cinco capas y la de los motores.

Los alias de compatibilidad que delegan el módulo entero mediante sys.modules
se resuelven a su implementación. Los imports que apuntan a esos alias siguen
formando parte del grafo y se atribuyen al paquete que proporciona el código.

Los motores y su orden están en docs/dev/arch-engines.json: cada módulo solo
puede importar de su motor o de los que tiene debajo, y todo módulo nuevo debe
pertenecer a uno. `pending` guarda la deuda conocida; solo puede encoger.
"""
from __future__ import annotations

import argparse
import ast
import json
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
ENGINES = Path("docs") / "dev" / "arch-engines.json"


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


def load(root: Path) -> tuple[dict, dict, dict, dict[str, str]]:
    """Archivos, árboles, paquetes y alias de compatibilidad de `backend/app`."""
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
    return paths, trees, packages, aliases


def canonical(name: str, aliases: dict[str, str]) -> str:
    seen = set()
    while name in aliases:
        if name in seen:
            raise ValueError(f"ciclo de alias de compatibilidad: {name}")
        seen.add(name)
        name = aliases[name]
    return name


def engine_of(name: str, owners: dict[str, str]) -> str | None:
    """Motor de un módulo: manda la entrada más concreta del mapa."""
    parts = name.split(".")[1:]
    while parts:
        if (owner := owners.get(".".join(parts))) is not None:
            return owner
        parts.pop()
    return None


def engines(root: Path, spec: dict) -> dict:
    """Deuda entre motores: {unassigned, new, known, stale, total}."""
    paths, trees, packages, aliases = load(root)
    modules = set(paths)
    rank = {name: index for index, name in enumerate(spec["order"])}
    owners = {entry: name for name, entries in spec["engines"].items() for entry in entries}
    code = [name for name in sorted(modules - aliases.keys()) if name != "app"]
    # Un __init__ sin código solo da nombre a la carpeta.
    unassigned = [name for name in code if engine_of(name, owners) is None and len(trees[name].body) > 1]
    pending = {(entry["from"], entry["to"]) for entry in spec.get("pending", [])}
    seen, against = set(), {}
    for source in code:
        origin = engine_of(source, owners)
        for node in ast.walk(trees[source]):
            for reference in imports(node, packages[source], modules):
                target = canonical(reference, aliases)
                destination = engine_of(target, owners)
                if origin is None or destination is None or origin == destination:
                    continue
                seen.add((source, target))
                if rank[origin] < rank[destination]:
                    against.setdefault((source, target), (
                        f"{paths[source].relative_to(root).as_posix()}:{node.lineno}: {origin} no puede depender de "
                        f"{destination} ({target}); baja la pieza común o recíbela como parámetro"))
    return {
        "unassigned": unassigned,
        "new": [text for edge, text in sorted(against.items()) if edge not in pending],
        "known": [text for edge, text in sorted(against.items()) if edge in pending],
        "stale": sorted(pending - against.keys()),
        "unknown": sorted(entry for entry in owners if f"app.{entry}" not in modules),
        "total": len(seen),
    }


def analyze(root: Path) -> tuple[dict, list[str], dict[str, str]]:
    app = root / "backend" / "app"
    paths, trees, packages, aliases = load(root)
    modules = set(paths)

    # Se comprueban también los alias que nadie importa actualmente.
    for name in aliases:
        canonical(name, aliases)

    domains = {path.name for path in app.iterdir() if path.is_dir() and not path.name.startswith("_")}
    graph = defaultdict(set)
    violations = []
    for source, tree in trees.items():
        if source == "app" or source in aliases:
            continue
        origin = source.split(".")[1]
        for node in ast.walk(tree):
            for reference in imports(node, packages[source], modules):
                target = canonical(reference, aliases)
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
    report = engines(args.root.resolve(), json.loads((args.root / ENGINES).read_text(encoding="utf-8")))
    for line in report["new"]:
        print(line)
    for key, label in (("unassigned", "sin motor"), ("unknown", "ya no existe"), ("stale", "deuda ya resuelta, retírala")):
        for item in report[key]:
            print(f"{label}: {item}")
    print(f"motores: {report['total']} dependencias, {len(report['new'])} nuevas en contra, {len(report['known'])} conocidas")
    return int(bool(reciprocal or violations or any(report[key] for key in ("new", "unassigned", "unknown", "stale"))))


if __name__ == "__main__":
    raise SystemExit(main())
