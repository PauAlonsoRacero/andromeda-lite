"""agent/codemode.py — «modo código» experimental (P46): el modelo escribe un script que llama a herramientas de SOLO
LECTURA desde un proceso aislado; solo su print() final vuelve al contexto.

Desactivado por defecto (flag `andromeda_code_mode`), solo niveles high/ultra con herramientas verificadas.

Puente: el proceso hijo recibe stubs Python generados para cada herramienta de solo lectura permitida; cada llamada viaja
como una línea JSON por stdout (`\x1eCALL {...}`) y la respuesta vuelve por stdin. El backend resuelve cada llamada con
el `resolver` que le pasan (en producción: gateway MCP → permisos → auditoría). Lo demás que imprima el script es la
salida, con tope de 1.500 tokens.

Aislamiento (capas, de fuera a dentro):
  1. `agent/sandbox.wrap_argv(network=False)` (bwrap/unshare en Linux, Seatbelt en macOS) cuando existe;
  2. entorno mínimo (`core/envutil.build_child_env`), cwd en un tmp propio, `python -I` (sin site ni PYTHON*);
  3. límites: 30 s de pared, 256 MB (RLIMIT_AS en Linux; en macOS RLIMIT_AS no se aplica y se usa RLIMIT_DATA si se
     puede), 20 llamadas, 1 MB por resultado intermedio;
  4. un audit hook (PEP 578, no se puede quitar desde Python) que deniega sockets, subprocesos, ctypes y abrir archivos
     fuera del tmp y de la biblioteca estándar.
La frontera de seguridad REAL es el sandbox del SO (1) más los límites (3). El audit hook (4) NO es una frontera: se elude
(p. ej. `_posixsubprocess.fork_exec`, medido en la auditoría 3-dic) y es solo mejor esfuerzo. Por eso `run` falla cerrado
(AND-05, `sandbox.blocked_by_policy`) cuando no hay aislamiento del SO y solo ejecuta sin él con `ANDROMEDA_SANDBOX=off`
explícito (ver ADR «Auditoría 3 dic: seguridad»).
"""
from __future__ import annotations

import asyncio
import json
import keyword
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Awaitable, Callable

MAX_SECONDS = 30.0
MAX_MEMORY = 256 * 1024 * 1024
MAX_CALLS = 20
MAX_INTERMEDIATE = 1024 * 1024
MAX_OUTPUT_TOKENS = 1500
_CHARS_POR_TOKEN = 3.2
_MARCA = "\x1eCALL "

Resolver = Callable[[str, dict], Awaitable[str]]


@dataclass
class ToolSpec:
    name: str
    description: str = ""
    params: dict = field(default_factory=dict)      # nombre → tipo JSON
    read_only: bool = False


def _ident(name: str) -> str:
    s = re.sub(r"\W", "_", name)
    if not s or s[0].isdigit() or keyword.iskeyword(s):
        s = "t_" + s
    return s


def exposed(tools: list[ToolSpec]) -> list[ToolSpec]:
    """Solo herramientas de solo lectura: una de escritura NUNCA se expone al script."""
    return [t for t in tools if t.read_only]


def stubs(tools: list[ToolSpec]) -> str:
    """Código Python con un stub por herramienta expuesta (firma y docstring cortos)."""
    out = []
    for t in exposed(tools):
        ps = [p for p in t.params if p.isidentifier() and not keyword.iskeyword(p)]
        firma = ", ".join(f"{p}=None" for p in ps)
        args = ", ".join(f"{p!r}: {p}" for p in ps)
        doc = (t.description or "").replace('"""', "'")[:160]
        out.append(f'def {_ident(t.name)}({firma}):\n    """{doc}"""\n    return _call({t.name!r}, {{{args}}})\n')
    return "\n".join(out)


def should_activate(enabled: bool, level: str, readonly_calls: int, intermediate_tokens: int) -> bool:
    """Activación automática: flag encendido, nivel high/ultra y (≥3 llamadas de solo lectura o intermedios > 2.000 tokens)."""
    return bool(enabled) and level in ("high", "ultra") and (readonly_calls >= 3 or intermediate_tokens > 2000)


_PRELUDIO = r'''
import sys, json, os
_TMP = os.path.realpath(os.getcwd())
_LIB = tuple(os.path.realpath(p) for p in {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix} if p)
_DENY = ("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
         "ctypes.", "_ctypes", "pty.", "os.kill", "os.putenv", "os.unsetenv", "winreg.", "webbrowser.")
def _hook(ev, args):
    if ev.startswith(_DENY):
        raise PermissionError("modo código: '" + ev + "' no está permitido")
    if ev == "open":
        ruta = args[0]
        if isinstance(ruta, int):
            return
        try:
            r = os.path.realpath(os.fsdecode(ruta))
        except Exception:
            raise PermissionError("modo código: ruta no válida")
        modo = args[1] if len(args) > 1 and isinstance(args[1], str) else "r"
        dentro = r == _TMP or r.startswith(_TMP + os.sep)
        lib = any(r == p or r.startswith(p + os.sep) for p in _LIB)
        if not (dentro or (lib and not any(c in modo for c in "wax+"))):
            raise PermissionError("modo código: solo se puede abrir el directorio temporal")
sys.addaudithook(_hook)
_IN, _OUT = sys.stdin, sys.stdout
def _call(name, args):
    _OUT.write("\x1eCALL " + json.dumps({"tool": name, "args": {k: v for k, v in args.items() if v is not None}}) + "\n")
    _OUT.flush()
    resp = json.loads(_IN.readline() or "{}")
    if "error" in resp:
        raise RuntimeError(resp["error"])
    return resp.get("result")
'''


def _limites():                                       # se ejecuta en el hijo antes de exec (solo POSIX)
    import resource
    for nombre in ("RLIMIT_AS", "RLIMIT_DATA"):
        lim = getattr(resource, nombre, None)
        if lim is None:
            continue
        try:
            resource.setrlimit(lim, (MAX_MEMORY, MAX_MEMORY))
            break
        except (ValueError, OSError):
            continue
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (int(MAX_SECONDS) + 1, int(MAX_SECONDS) + 1))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    except (ValueError, OSError):
        pass


@dataclass
class CodeResult:
    ok: bool
    output: str
    calls: int
    error: str = ""
    intermediate_chars: int = 0                      # cuánto NO entró al contexto gracias al modo código


async def run(script: str, tools: list[ToolSpec], resolver: Resolver, *, max_seconds: float = MAX_SECONDS,
              max_calls: int = MAX_CALLS, use_os_sandbox: bool = True, files: dict[str, bytes] | None = None) -> CodeResult:
    """`files` (NEW-51): copias de las entradas autorizadas que el script puede leer en `inputs/<nombre>`; nada más del disco."""
    from app.platform_support.env import build_child_env
    permitidas = {t.name for t in exposed(tools)}
    codigo = _PRELUDIO + "\n" + stubs(tools) + "\n# --- script del modelo ---\n" + script
    with tempfile.TemporaryDirectory(prefix="andromeda-code-") as tmp:
        if files:
            os.makedirs(os.path.join(tmp, "inputs"), exist_ok=True)
            for nombre, datos in files.items():
                if not re.fullmatch(r"[\w.-]{1,80}", nombre) or nombre.startswith("."):
                    return CodeResult(False, "", 0, f"nombre de entrada no válido: {nombre[:40]}")
                with open(os.path.join(tmp, "inputs", nombre), "wb") as fh:
                    fh.write(datos)
        argv = [sys.executable, "-I", "-X", "utf8", "-c", codigo]     # -I no hace caso de PYTHONIOENCODING
        # Auditoría 3-dic #2: falla cerrado (AND-05). Sin aislamiento del SO NO se ejecuta, salvo ANDROMEDA_SANDBOX=off explícito.
        from app.execution import sandbox
        info = sandbox.detect()
        motivo = sandbox.blocked_by_policy(info)
        if motivo is None and not use_os_sandbox and info.kind not in ("bwrap", "seatbelt", "appcontainer", "off"):
            motivo = ("modo código sin aislamiento del SO: no se ejecuta (instala bubblewrap/Seatbelt/AppContainer o "
                      "acepta explícitamente ANDROMEDA_SANDBOX=off)")
        if motivo:
            return CodeResult(False, "", 0, motivo)
        if use_os_sandbox:
            try:
                argv = sandbox.wrap_argv(argv, tmp, info, network=False)
            except Exception as exc:                  # noqa: BLE001 — no se traga: se devuelve como error (sin ejecutar)
                return CodeResult(False, "", 0, f"no se pudo aplicar el aislamiento del SO: {str(exc)[:200]}")
        # sin variables del usuario: solo lo que el intérprete necesita para arrancar (SYSTEMROOT en Windows); HOME = tmp
        minimo = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "LANG", "LC_ALL")}
        env = build_child_env("codemode", source=minimo, extra={"HOME": tmp, "TMPDIR": tmp, "PYTHONIOENCODING": "utf-8"})
        kw = {"preexec_fn": _limites} if os.name == "posix" else {}
        proc = await asyncio.create_subprocess_exec(*argv, cwd=tmp, env=env, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                    limit=MAX_INTERMEDIATE * 2, **kw)
        salida: list[str] = []
        llamadas, intermedio, error = 0, 0, ""

        async def bucle():
            nonlocal llamadas, intermedio, error
            if not (proc.stdout and proc.stdin):          # 5-dic: un assert desaparece con -O
                raise RuntimeError("el subproceso no abrió sus tuberías")
            while True:
                linea = await proc.stdout.readline()
                if not linea:
                    return
                texto = linea.decode("utf-8", "replace")
                if not texto.startswith(_MARCA):
                    salida.append(texto)
                    continue
                llamadas += 1
                try:
                    req = json.loads(texto[len(_MARCA):])
                except ValueError:
                    req = {}
                nombre = str(req.get("tool", ""))
                if llamadas > max_calls:
                    resp = {"error": f"límite de {max_calls} llamadas a herramientas"}
                    error = resp["error"]
                elif nombre not in permitidas:
                    resp = {"error": f"herramienta no disponible en modo código: {nombre}"}
                else:
                    try:
                        r = await resolver(nombre, req.get("args") or {})
                        r = r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, default=str)
                        if len(r.encode("utf-8")) > MAX_INTERMEDIATE:
                            resp = {"error": "resultado intermedio de más de 1 MB"}
                        else:
                            intermedio += len(r)
                            resp = {"result": r}
                    except Exception as exc:          # noqa: BLE001 — el error vuelve al script
                        resp = {"error": str(exc)[:300]}
                proc.stdin.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                await proc.stdin.drain()

        try:
            await asyncio.wait_for(asyncio.gather(bucle(), proc.wait()), timeout=max_seconds)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return CodeResult(False, "", llamadas, f"tiempo agotado ({int(max_seconds)} s)", intermedio)
        err = (await proc.stderr.read()).decode("utf-8", "replace") if proc.stderr else ""
        texto = "".join(salida)
        tope = int(MAX_OUTPUT_TOKENS * _CHARS_POR_TOKEN)
        if len(texto) > tope:
            texto = texto[:tope] + f"\n[… salida recortada a {MAX_OUTPUT_TOKENS} tokens]"
        ok = proc.returncode == 0 and not error
        if proc.returncode != 0 and not error:
            error = (err.strip().splitlines() or ["error"])[-1][:300]
        return CodeResult(ok, texto, llamadas, error, intermedio)
