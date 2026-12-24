"""eval/std/code_exec.py — ejecución AISLADA del código generado (HumanEval+/MBPP+/LiveCodeBench), sin red.

Aislamiento: el MISMO de `run_command` (`app.agent.sandbox.wrap_argv(network=False)`: bubblewrap/unshare en Linux, Seatbelt en
macOS) + carpeta temporal propia, entorno vacío, `python -I`, límites de CPU/memoria/archivos (POSIX) y tiempo de pared.
Si no hay mecanismo de aislamiento, NO se ejecuta (estado «sin_aislamiento») salvo que se pida expresamente
(`permitir_sin_aislamiento=True`, p. ej. en los tests con programas inventados).

Puntuación:
· HumanEval+/MBPP+ (EvalPlus): la salida de referencia se calcula con la `canonical_solution` sobre `base_input` y `plus_input`
  y se compara con la del candidato (igualdad, o `atol` para flotantes), como `evalplus.evaluate`. pass@1 «base» = solo
  base_input; «plus» = base + plus. Diferencia: EvalPlus fija un límite de tiempo POR entrada derivado de la referencia; aquí hay
  un límite global por tarea (`timeout`).
· LiveCodeBench: pruebas stdin (salida línea a línea sin espacios finales; números con tolerancia 1e-6) y funcionales
  (`Solution().<func_name>(*args)` con argumentos JSON por línea), como `lcb_runner`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

LIMITE_MEMORIA = 1024 ** 3


def _limites():                                       # en el hijo antes de exec (POSIX)
    try:
        import resource
        for nombre in ("RLIMIT_AS", "RLIMIT_DATA"):
            lim = getattr(resource, nombre, None)
            if lim is not None:
                try:
                    resource.setrlimit(lim, (LIMITE_MEMORIA, LIMITE_MEMORIA))
                    break
                except (ValueError, OSError):
                    continue
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    except Exception:                                 # noqa: BLE001
        pass


def aislamiento() -> dict:
    try:
        from app.agent import sandbox
        i = sandbox.detect()
        return {"kind": i.kind, "available": bool(i.available and i.network_blocked)}
    except Exception as exc:                          # noqa: BLE001
        return {"kind": "none", "available": False, "error": str(exc)[:80]}


def correr(codigo: str, *, stdin: str = "", timeout: float = 10.0, permitir_sin_aislamiento: bool = False) -> dict:
    ais = aislamiento()
    if not ais["available"] and not permitir_sin_aislamiento:
        return {"ok": False, "estado": "sin_aislamiento", "stdout": "", "stderr": "", "rc": None, "aislamiento": ais["kind"]}
    with tempfile.TemporaryDirectory(prefix="andromeda-std-") as d:
        prog = Path(d) / "prog.py"
        prog.write_text(codigo, encoding="utf-8")
        argv = [sys.executable, "-I", str(prog)]
        if ais["available"]:
            from app.agent import sandbox
            argv = sandbox.wrap_argv(argv, Path(d), network=False)
        try:
            cp = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout, cwd=d,
                                env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"},
                                preexec_fn=_limites if os.name == "posix" else None)
        except subprocess.TimeoutExpired:
            return {"ok": False, "estado": "timeout", "stdout": "", "stderr": "", "rc": None, "aislamiento": ais["kind"]}
        return {"ok": cp.returncode == 0, "estado": "ok" if cp.returncode == 0 else "error", "stdout": cp.stdout[-200_000:],
                "stderr": cp.stderr[-4000:], "rc": cp.returncode, "aislamiento": ais["kind"]}


def extraer_codigo(texto: str, entry_point: str | None = None) -> str:
    bloques = re.findall(r"```(?:python|py|Python)?\s*\n(.*?)```", texto or "", re.S)
    if entry_point:
        for b in bloques:
            if re.search(rf"def\s+{re.escape(entry_point)}\s*\(", b):
                return b
    if bloques:
        return max(bloques, key=len)
    return texto or ""


_EVALPLUS = r'''
import json, math, sys
DATOS = json.loads(sys.stdin.read())
def cargar(src, nombre):
    ns = {"__name__": "evalplus_ns"}
    exec(compile(src, "<%s>" % nombre, "exec"), ns)
    return ns[DATOS["entry_point"]]
ref = cargar(DATOS["canonical"], "canonical")
try:
    cand = cargar(DATOS["candidato"], "candidato")
except BaseException as e:
    print(json.dumps({"compila": False, "error": type(e).__name__})); sys.exit(0)
def igual(a, b, atol):
    if isinstance(a, float) or isinstance(b, float):
        try:
            return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=max(atol, 1e-6))
        except Exception:
            return False
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(igual(x, y, atol) for x, y in zip(a, b))
    return a == b
res = {}
for grupo in ("base", "plus"):
    ok = True
    for args in DATOS[grupo]:
        try:
            esperado = ref(*json.loads(json.dumps(args)))
        except BaseException:
            continue
        try:
            obtenido = cand(*json.loads(json.dumps(args)))
        except BaseException:
            ok = False; break
        if not igual(obtenido, esperado, DATOS["atol"]):
            ok = False; break
    res[grupo] = ok
print(json.dumps({"compila": True, **res}))
'''


def evalplus_puntuar(item: dict, codigo: str, *, timeout: float = 60.0, permitir_sin_aislamiento: bool = False) -> dict:
    canon = item["prompt"] + item["canonical_solution"] if "def " + item["entry_point"] not in item["canonical_solution"] \
        else item["canonical_solution"]
    if not re.search(rf"def\s+{re.escape(item['entry_point'])}\s*\(", codigo):
        codigo = item["prompt"] + codigo                      # el modelo devolvió solo el cuerpo
    datos = {"entry_point": item["entry_point"], "canonical": canon, "candidato": codigo, "atol": float(item.get("atol") or 0),
             "base": item.get("base_input") or [], "plus": item.get("plus_input") or []}
    r = correr(_EVALPLUS, stdin=json.dumps(datos), timeout=timeout, permitir_sin_aislamiento=permitir_sin_aislamiento)
    if r["estado"] in ("sin_aislamiento",):
        return {"estado": r["estado"], "base": False, "plus": False}
    try:
        out = json.loads(r["stdout"].strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"estado": r["estado"], "base": False, "plus": False}
    base = bool(out.get("compila") and out.get("base"))
    return {"estado": "ok", "base": base, "plus": base and bool(out.get("plus"))}


def _salida_igual(obtenida: str, esperada: str) -> bool:
    a = [x.rstrip() for x in obtenida.strip().splitlines()]
    b = [x.rstrip() for x in esperada.strip().splitlines()]
    if a == b:
        return True
    if len(a) != len(b):
        return False
    for x, y in zip(a, b, strict=False):
        if x == y:
            continue
        tx, ty = x.split(), y.split()
        if len(tx) != len(ty):
            return False
        for u, v in zip(tx, ty, strict=False):
            try:
                if abs(float(u) - float(v)) > 1e-6:
                    return False
            except ValueError:
                if u != v:
                    return False
    return True


_FUNCIONAL = r'''
import json, sys
D = json.loads(sys.stdin.read())
ns = {"__name__": "lcb_ns"}
exec(compile("from typing import *\nimport collections, heapq, math, itertools, bisect, functools\n" + D["codigo"], "<cand>", "exec"), ns)
f = getattr(ns["Solution"](), D["func"])
args = [json.loads(x) for x in D["entrada"].split("\n") if x.strip()]
print(json.dumps(f(*args)))
'''


def lcb_puntuar(item: dict, codigo: str, pruebas: list[dict], *, timeout: float = 10.0, permitir_sin_aislamiento: bool = False) -> dict:
    meta = item.get("metadata") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    for t in pruebas:
        if t.get("testtype") == "functional":
            r = correr(_FUNCIONAL, stdin=json.dumps({"codigo": codigo, "func": meta.get("func_name", ""), "entrada": t["input"]}),
                       timeout=timeout, permitir_sin_aislamiento=permitir_sin_aislamiento)
            if r["estado"] == "sin_aislamiento":
                return {"estado": "sin_aislamiento", "ok": False}
            try:
                ok = r["ok"] and json.loads(r["stdout"].strip().splitlines()[-1]) == json.loads(t["output"])
            except (ValueError, IndexError):
                ok = False
        else:
            r = correr(codigo, stdin=t["input"], timeout=timeout, permitir_sin_aislamiento=permitir_sin_aislamiento)
            if r["estado"] == "sin_aislamiento":
                return {"estado": "sin_aislamiento", "ok": False}
            ok = r["ok"] and _salida_igual(r["stdout"], t["output"])
        if not ok:
            return {"estado": "ok", "ok": False}
    return {"estado": "ok", "ok": bool(pruebas)}
