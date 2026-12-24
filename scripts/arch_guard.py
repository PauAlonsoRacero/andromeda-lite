#!/usr/bin/env python3
"""scripts/arch_guard.py — AND-62/AND-118: reglas de arquitectura EJECUTABLES (comprobación estática con `ast`, sin importar la app).

Uso:
  python scripts/arch_guard.py --check [--root RAIZ] [--baseline docs/dev/arch-baseline.json] [--json]
  Código de salida 1 si hay una violación NUEVA (no recogida en el baseline). Las excepciones del baseline se listan como «conocidas».
  Una entrada del baseline que ya no se produce se avisa (hay que retirarla), pero no falla.

Invariantes (pocas y comprobables; no se prohíbe el acoplamiento por estética):
  AR-ROUTES-EXECUTOR   backend/app/routes/** no importa los ejecutores (app.core.executor, app.core.executor_multi, app.mcp.executor).
  AR-ROUTES-TOOLCALL   backend/app/routes/** no invoca `<registry>.call` (las herramientas solo las lanza el bucle del agente).
  AR-TOOL-POLICY       todo módulo que referencia `<registry>.call` también consulta la política (`.decide(`).
  AR-PROVIDER-ADAPTER  fuera de backend/app/providers no se importan las implementaciones (providers.ollama / providers.openai_compat);
                       se usa el adaptador: `app.providers` (get_provider / registry) o `app.providers.registry.provider_for`.
Cada hallazgo se da como `archivo:línea: [REGLA] qué pasa — cómo arreglarlo`. El baseline documenta la deuda actual con motivo.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
BASELINE = RAIZ / "docs" / "dev" / "arch-baseline.json"
APP = Path("backend") / "app"

EJECUTORES = (
    "app.core.executor", "app.core.executor_multi", "app.mcp.executor",
    "app.execution.specialists", "app.execution.specialist_batch", "app.execution.mcp_executor", "app.harness.query_loop", "app.harness.chat_stream",
)
IMPLEMENTACIONES = ("app.providers.ollama", "app.providers.openai_compat")
REGISTRY_NOMBRES = {"registry", "reg", "_registry", "tool_registry", "treg", "_reg"}

ARREGLOS = {
    "AR-ROUTES-EXECUTOR": "mueve la lógica a un servicio (app/core, app/mcp) y que la ruta llame al servicio, o registra la excepción con motivo en docs/dev/arch-baseline.json",
    "AR-ROUTES-TOOLCALL": "las herramientas las ejecuta el bucle del agente (app/harness/query_loop.py) tras PermissionEngine.decide; llama a ese flujo, no al registro",
    "AR-TOOL-POLICY": "consulta `engine.decide(nombre, args)` antes de `registry.call(...)` (y respeta «ask»/«deny»), como hacen agent/loop.py y skills/workflows.py",
    "AR-PROVIDER-ADAPTER": "usa `from app.providers import get_provider` o `app.providers.registry.provider_for(...)` en vez de la implementación concreta",
}


def _modulos_importados(nodo: ast.AST, paquete: list[str]) -> list[str]:
    """Nombres de módulo absolutos que importa un nodo Import/ImportFrom (resuelve importaciones relativas y `from pkg import mod`)."""
    out: list[str] = []
    if isinstance(nodo, ast.Import):
        out += [a.name for a in nodo.names]
    elif isinstance(nodo, ast.ImportFrom):
        if nodo.level:
            base = paquete[: len(paquete) - (nodo.level - 1)] if nodo.level - 1 <= len(paquete) else []
            mod = ".".join([*base, *( [nodo.module] if nodo.module else [] )])
        else:
            mod = nodo.module or ""
        if mod:
            out.append(mod)
            out += [f"{mod}.{a.name}" for a in nodo.names if a.name != "*"]
    return out


def _empieza(mod: str, prefijos: tuple[str, ...]) -> str | None:
    for p in prefijos:
        if mod == p or mod.startswith(p + "."):
            return p
    return None


def _nombre_receptor(v: ast.AST) -> str:
    if isinstance(v, ast.Name):
        return v.id
    if isinstance(v, ast.Attribute):
        return v.attr
    return ""


def scan_file(rel: str, src: str) -> list[dict]:
    """Hallazgos de un archivo (`rel` con «/», relativo a la raíz del repo)."""
    try:
        arbol = ast.parse(src)
    except SyntaxError:
        return []
    paquete = rel[: -len(".py")].split("/")
    paquete = paquete[paquete.index("app"):] if "app" in paquete else paquete
    paquete = paquete[:-1]                                   # el paquete que contiene el módulo
    en_rutas = rel.startswith("backend/app/routes/")
    en_providers = rel.startswith("backend/app/providers/")
    hallazgos: list[dict] = []
    usos_call: list[ast.Attribute] = []
    hay_decide = False
    for n in ast.walk(arbol):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            vistos = set()
            for mod in _modulos_importados(n, paquete):
                if en_rutas and (p := _empieza(mod, EJECUTORES)) and p not in vistos:
                    vistos.add(p)
                    hallazgos.append({"rule": "AR-ROUTES-EXECUTOR", "file": rel, "line": n.lineno, "target": p})
                if not en_providers and (p := _empieza(mod, IMPLEMENTACIONES)) and p not in vistos:
                    vistos.add(p)
                    hallazgos.append({"rule": "AR-PROVIDER-ADAPTER", "file": rel, "line": n.lineno, "target": p})
        elif isinstance(n, ast.Attribute):
            if n.attr == "call" and _nombre_receptor(n.value) in REGISTRY_NOMBRES:
                usos_call.append(n)
            elif n.attr == "decide" and isinstance(n.ctx, ast.Load):
                hay_decide = True
    for u in usos_call:
        if en_rutas:
            hallazgos.append({"rule": "AR-ROUTES-TOOLCALL", "file": rel, "line": u.lineno, "target": f"{_nombre_receptor(u.value)}.call"})
        if not hay_decide:
            hallazgos.append({"rule": "AR-TOOL-POLICY", "file": rel, "line": u.lineno, "target": f"{_nombre_receptor(u.value)}.call"})
    return hallazgos


def scan(root: Path) -> list[dict]:
    base = root / APP
    out: list[dict] = []
    for p in sorted(base.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(root).as_posix()
        out += scan_file(rel, p.read_text(encoding="utf-8", errors="replace"))
    return out


def _clave(h: dict) -> tuple[str, str, str]:
    return (h["rule"], h["file"], h["target"])


def load_baseline(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("exceptions", [])


def evaluate(root: Path, baseline: list[dict]) -> dict:
    """{new, known, stale}: `new` hace fallar; `known` es la deuda documentada; `stale` son entradas del baseline ya sin efecto."""
    hall = scan(root)
    permitidas = {(e["rule"], e["file"], e["target"]): e for e in baseline}
    cupo = {k: int(e.get("count", 1)) for k, e in permitidas.items()}      # nº de apariciones toleradas por clave (una más = nueva)
    nuevas, conocidas = [], []
    for h in hall:
        k = _clave(h)
        if cupo.get(k, 0) > 0:
            cupo[k] -= 1
            conocidas.append({**h, "reason": permitidas[k].get("reason", "")})
        else:
            nuevas.append(h)
    vivas = {_clave(h) for h in hall}
    obsoletas = [e for e in baseline if (e["rule"], e["file"], e["target"]) not in vivas]
    return {"new": nuevas, "known": conocidas, "stale": obsoletas}


def formato(h: dict) -> str:
    return f"{h['file']}:{h['line']}: [{h['rule']}] usa `{h['target']}` — {ARREGLOS[h['rule']]}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="falla (exit 1) si hay violaciones fuera del baseline")
    ap.add_argument("--root", default=str(RAIZ))
    ap.add_argument("--baseline", default=str(BASELINE))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = evaluate(Path(a.root), load_baseline(Path(a.baseline)))
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        for h in res["new"]:
            print("✗ " + formato(h))
        for h in res["known"]:
            print(f"· conocida ({h['reason'][:60]}): {h['file']}:{h['line']} [{h['rule']}] {h['target']}")
        for e in res["stale"]:
            print(f"⚠ baseline obsoleto (retíralo de docs/dev/arch-baseline.json): {e['rule']} {e['file']} {e['target']}")
        print(f"arch_guard: {len(res['new'])} nuevas, {len(res['known'])} conocidas, {len(res['stale'])} obsoletas")
    return 1 if res["new"] and a.check else 0


if __name__ == "__main__":
    sys.exit(main())
