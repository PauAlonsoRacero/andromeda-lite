"""output_compress.py — CTX-15D-2: compresor de salidas de comandos ligado al harness (idea de rtk, «Rust Token Killer», MIT).

rtk es un proxy de CLI que reescribe `git status` → `rtk git status` y filtra la salida antes de que llegue al modelo (60-90 % menos
tokens en sus medidas). Aquí no hace falta proxy ni binario: el harness YA ejecuta los comandos (`run_command`), así que el filtro se
aplica justo antes de devolver la salida al modelo, con las mismas tres promesas:
  · nunca bloquea   — si un filtro falla, se devuelve la salida tal cual;
  · nunca peor      — si lo filtrado no es claramente menor, se devuelve la salida tal cual;
  · nada oculto     — la salida COMPLETA se archiva (sin secretos, mcp/spill) y el aviso dice cómo leerla: read_tool_result(id).
    Sin archivo posible solo se aplica la limpieza SIN PÉRDIDA (ANSI, barras de progreso, líneas repetidas consecutivas).

Filtros por comando (el primer token del argv y su subcomando): git status/diff/log/escrituras, tests (pytest, vitest/jest/npm test,
cargo test, go test), linters (ruff, eslint, mypy, tsc, flake8 → agrupados por regla), búsquedas (grep/rg → agrupadas por archivo),
listados (find/ls/tree → por carpeta), instaladores (pip/npm/pnpm/yarn/cargo build → sin progreso) y uno genérico (cabeza + errores + cola).
Un fallo (código ≠ 0) conserva SIEMPRE las líneas de error.

Interruptores: ANDROMEDA_OUTPUT_COMPRESS=0 lo apaga; `raw: true` en la llamada a run_command lo salta una vez.
Contabilidad (como `rtk gain`): `gain_report()` da caracteres y tokens estimados ahorrados por filtro en este proceso; la herramienta
`context_stats` los enseña. El texto sigue siendo DATO del comando (no instrucciones); el filtro no añade contenido propio salvo el aviso.
"""
from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass

MIN_CHARS = 600                  # por debajo no compensa: el aviso costaría casi lo mismo
MIN_GAIN = 0.15                  # «nunca peor»: lo filtrado debe ahorrar al menos un 15 %
LINE_CHARS = 220                 # líneas más largas se cortan (grep/rg, logs minificados)
GENERIC_HEAD, GENERIC_TAIL, GENERIC_ERRORS = 40, 30, 25
PER_FILE_MATCHES = 5
FAIL_BLOCK_LINES = 30
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_PROGRESS = re.compile(r"^\s*(?:\[?[=#>\-.\s]{6,}\]?\s*\d{1,3}(?:\.\d+)?\s*%|\d{1,3}%\s*\|[█▉▊▋▌▍▎▏ #=\-]*\||.*\b\d{1,3}%\s*$|"
                       r"(?:Downloading|Descargando|Progress|Receiving objects|Resolving deltas|Counting objects|Compressing objects|"
                       r"Unpacking objects|remote: (?:Counting|Compressing|Enumerating))\b.*\d+%.*)$", re.I)
_ERR = re.compile(r"\b(?:error|errors|failed|failure|fail|fatal|exception|traceback|panic|assert(?:ion)?|"
                  r"cannot|could not|no such|not found|denied|undefined|segmentation|warning|warn)\b|^E\s|^\s*File \".*\", line \d+|✗|×|✘",
                  re.I)


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_OUTPUT_COMPRESS", "").strip().lower() not in ("0", "false", "no", "off")


@dataclass
class Compressed:
    text: str
    filter: str
    raw_chars: int
    out_chars: int
    lossless: bool

    @property
    def changed(self) -> bool:
        return self.out_chars < self.raw_chars


# ── limpieza sin pérdida ───────────────────────────────────────────────────────────────────────────
def clean(text: str) -> str:
    """Quita ANSI, resuelve retornos de carro (barras que se repintan), quita líneas de progreso y colapsa repeticiones seguidas."""
    t = _ANSI.sub("", text or "")
    lineas = []
    for ln in t.replace("\r\n", "\n").split("\n"):
        if "\r" in ln:
            ln = [p for p in ln.split("\r") if p.strip()][-1:] or [""]
            ln = ln[0]
        if _PROGRESS.match(ln):
            continue
        lineas.append(ln.rstrip())
    out: list[str] = []
    prev, n = None, 0
    for ln in lineas + [None]:
        if ln == prev:
            n += 1
            continue
        if prev is not None:
            out.append(prev if n == 1 else f"{prev}  [×{n}]")
        prev, n = ln, 1
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def _cut(ln: str, n: int = LINE_CHARS) -> str:
    return ln if len(ln) <= n else ln[:n] + f"… [+{len(ln) - n}]"


def _errors(lines: list[str], cap: int = GENERIC_ERRORS) -> list[str]:
    return [_cut(ln) for ln in lines if _ERR.search(ln)][:cap]


# ── filtros ────────────────────────────────────────────────────────────────────────────────────────
def _git_status(lines: list[str], code) -> str | None:
    grupos: OrderedDict[str, list[str]] = OrderedDict()
    rama, extra, seccion = "", [], ""
    for ln in lines:
        s = ln.strip()
        if s.startswith(("On branch", "En la rama", "HEAD detached")):
            rama = s
        elif s.startswith(("Your branch", "Tu rama")):
            extra.append(s)
        elif s.startswith(("Changes to be committed", "Cambios a ser confirmados")):
            seccion = "preparados"
        elif s.startswith(("Changes not staged", "Cambios no rastreados para el commit")):
            seccion = "sin preparar"
        elif s.startswith(("Untracked files", "Archivos sin seguimiento")):
            seccion = "sin seguimiento"
        elif s.startswith("(") or not s:
            continue
        elif m := re.match(r"^(modified|new file|deleted|renamed|modificados|nuevos archivos|borrados|renombrados):\s+(.*)$", s):
            grupos.setdefault(f"{seccion or 'cambios'} · {m.group(1)}", []).append(m.group(2))
        elif m := re.match(r"^([ MADRCU?!]{2})\s+(.+)$", ln):             # formato --short/--porcelain
            grupos.setdefault(m.group(1).strip() or "?", []).append(m.group(2))
        elif seccion == "sin seguimiento":
            grupos.setdefault("sin seguimiento", []).append(s)
        elif s.startswith(("nothing to commit", "nada para hacer commit", "no changes added")):
            extra.append(s)
    if not grupos and not rama:
        return None
    out = [x for x in [rama] + extra if x]
    for k, v in grupos.items():
        muestra = ", ".join(v[:25]) + (f" … (+{len(v) - 25})" if len(v) > 25 else "")
        out.append(f"{k} ({len(v)}): {muestra}")
    return "\n".join(out)


def _git_diff(lines: list[str], code) -> str | None:
    out: list[str] = []
    archivo_lineas = 0
    contexto_prev = False
    stats: list[tuple[str, int, int]] = []
    for ln in lines:
        if ln.startswith("diff --git"):
            m = re.search(r" b/(.+)$", ln)
            stats.append((m.group(1) if m else ln[11:], 0, 0))
            out.append(f"=== {stats[-1][0]}")
            archivo_lineas, contexto_prev = 0, False
        elif ln.startswith(("index ", "--- ", "+++ ", "similarity", "rename ", "new file mode", "deleted file mode", "old mode", "new mode")):
            if ln.startswith(("rename ", "new file mode", "deleted file mode")):
                out.append(ln)
        elif ln.startswith("@@"):
            out.append(ln.split("@@")[1].strip() and "@@" + ln.split("@@")[1] + "@@")
            contexto_prev = False
        elif ln.startswith(("+", "-")):
            if stats:
                f, a, b = stats[-1]
                stats[-1] = (f, a + ln.startswith("+"), b + ln.startswith("-"))
            archivo_lineas += 1
            if archivo_lineas <= 120:
                out.append(_cut(ln))
            elif archivo_lineas == 121:
                out.append("  … [más cambios en este archivo: ver salida completa]")
            contexto_prev = False
        elif not contexto_prev and archivo_lineas <= 120:     # una sola línea de contexto entre cambios
            out.append(_cut(ln))
            contexto_prev = True
    if not stats:
        return None
    resumen = ", ".join(f"{f} +{a}/-{b}" for f, a, b in stats[:30]) + (f" … (+{len(stats) - 30} archivos)" if len(stats) > 30 else "")
    return f"{len(stats)} archivo(s): {resumen}\n" + "\n".join(out)


def _git_log(lines: list[str], code) -> str | None:
    commits, cur = [], None
    for ln in lines:
        if m := re.match(r"^commit ([0-9a-f]{7,40})", ln):
            cur = {"h": m.group(1)[:8], "d": "", "s": ""}
            commits.append(cur)
        elif cur is not None and ln.startswith("Date:"):
            cur["d"] = ln[5:].strip()[:24]
        elif cur is not None and ln.startswith("    ") and not cur["s"] and ln.strip():
            cur["s"] = _cut(ln.strip(), 120)
    if len(commits) < 2:
        return None
    return "\n".join(f"{c['h']} {c['s']}" + (f"  ({c['d']})" if c["d"] else "") for c in commits)


def _git_write(lines: list[str], code) -> str | None:
    if code not in (0, None):
        return None
    utiles = [ln for ln in lines if ln.strip() and not ln.startswith(("remote:", "To ", "Enumerating", "Writing objects", "Delta"))]
    if not utiles:
        return "ok"
    return "ok · " + " | ".join(_cut(u.strip(), 160) for u in utiles[-3:])


_SUMMARY = re.compile(r"(?:=+ .*\b(?:passed|failed|error|errors|skipped|no tests ran)\b.* =+$|^\s*Tests?:\s|^\s*Test Files\s|"
                      r"^\s*test result:|^(?:ok|FAIL|PASS)\s+\S+|^\s*\d+ (?:passing|failing|pending)|^Ran \d+ tests?|^(?:OK|FAILED)\b|"
                      r"\b\d+ (?:passed|failed)\b)", re.I)
_FAIL_LINE = re.compile(r"^(?:FAILED|ERROR)\s|^FAIL\s|^\s*(?:✗|×|✘|●)\s|^--- FAIL|^test .* \.\.\. FAILED|panicked at|^E\s{2,}|AssertionError")


def _tests(lines: list[str], code) -> str | None:
    resumen = [_cut(ln.strip("= ").strip()) for ln in lines if _SUMMARY.search(ln)]
    if code in (0, None) and resumen:
        return "\n".join(dict.fromkeys(resumen[-3:]))
    fallos = [_cut(ln) for ln in lines if _FAIL_LINE.search(ln)]
    bloques: list[str] = []
    cur: list[str] = []
    dentro = False
    for ln in lines:                                               # bloques «____ test_x ____» de pytest (o FAILURES de unittest)
        if re.match(r"^_{3,} .+ _{3,}$|^={3,} (?:FAIL|ERROR): ", ln):
            if cur:
                bloques.append("\n".join(cur[-FAIL_BLOCK_LINES:]))
            cur, dentro = [ln], True
        elif re.match(r"^={3,} (?:short test summary|warnings summary)", ln) or re.match(r"^-{3,} Captured", ln):
            if cur:
                bloques.append("\n".join(cur[-FAIL_BLOCK_LINES:]))
            cur, dentro = [], False
        elif dentro:
            cur.append(_cut(ln))
    if cur:
        bloques.append("\n".join(cur[-FAIL_BLOCK_LINES:]))
    if not (fallos or bloques or resumen):
        return None
    partes = []
    if bloques:
        partes.append("\n".join(bloques[:8]) + (f"\n… [+{len(bloques) - 8} bloques de fallo]" if len(bloques) > 8 else ""))
    if fallos:
        partes.append("Fallos:\n" + "\n".join(list(dict.fromkeys(fallos))[:40]))
    if resumen:
        partes.append("\n".join(dict.fromkeys(resumen[-3:])))
    return "\n".join(partes)


_LINT = re.compile(r"^(?P<f>[^\s:][^:]*):(?P<l>\d+)(?::(?P<c>\d+))?:?\s+(?:(?:error|warning)\s*:?\s*)?(?P<r>[A-Z]{1,4}\d{2,4}|TS\d{3,5}|"
                   r"[a-z][\w-]*/[\w-]+|[a-z]+(?:-[a-z]+)+)?\b\s*(?P<m>.*)$")


def _lint(lines: list[str], code) -> str | None:
    reglas: OrderedDict[str, list[str]] = OrderedDict()
    mensajes: dict[str, str] = {}
    otras = []
    cabecera = None                                                # formato «full» de ruff: «E501 mensaje» y debajo «--> ruta:l:c»
    for ln in lines:
        if mh := re.match(r"^([A-Z]{1,4}\d{2,4}|[a-z][\w-]*/[\w-]+)\s+(?:\[\*\]\s+)?(.+)$", ln.strip()):
            cabecera = (mh.group(1), mh.group(2))
            continue
        if (ma := re.match(r"^\s*-->\s*(\S+?):(\d+)(?::\d+)?\s*$", ln)) and cabecera:
            reglas.setdefault(cabecera[0], []).append(f"{ma.group(1)}:{ma.group(2)}")
            mensajes.setdefault(cabecera[0], _cut(cabecera[1], 100))
            cabecera = None
            continue
        if re.match(r"^\s*(?:\d+\s*)?\|", ln) or re.match(r"^\s*(?:help|note|=)\b", ln.strip()):
            continue                                               # marco de código y ayudas de cada hallazgo
        m = _LINT.match(ln.strip())
        if m and m.group("f") and not m.group("f").startswith(("http", "  ")):
            r = m.group("r") or "otros"
            reglas.setdefault(r, []).append(f"{m.group('f')}:{m.group('l')}")
            mensajes.setdefault(r, _cut(m.group("m"), 100))
        elif ln.strip() and not ln.startswith(" "):
            otras.append(_cut(ln.strip()))
    if sum(len(v) for v in reglas.values()) < 3:
        return None
    out = [f"{r} ×{len(v)} — {mensajes.get(r, '')}\n   " + ", ".join(v[:12]) + (f" … (+{len(v) - 12})" if len(v) > 12 else "")
           for r, v in sorted(reglas.items(), key=lambda kv: -len(kv[1]))]
    return "\n".join(out + otras[-3:])


def _grep(lines: list[str], code) -> str | None:
    por: OrderedDict[str, list[str]] = OrderedDict()
    for ln in lines:
        m = re.match(r"^([^:\n]+?):(\d+)[:\-](.*)$", ln) or re.match(r"^([^:\n]+?):(.*)$", ln)
        if not m:
            continue
        if m.lastindex == 3:
            por.setdefault(m.group(1), []).append(f"{m.group(2)}: {_cut(m.group(3).strip(), 160)}")
        else:
            por.setdefault(m.group(1), []).append(_cut(m.group(2).strip(), 160))
    total = sum(len(v) for v in por.values())
    if total < 8 or len(por) < 2:
        return None
    out = [f"{total} coincidencias en {len(por)} archivo(s)"]
    for f, v in por.items():
        out.append(f"{f} ({len(v)})")
        out += [f"  {x}" for x in v[:PER_FILE_MATCHES]] + ([f"  … +{len(v) - PER_FILE_MATCHES}"] if len(v) > PER_FILE_MATCHES else [])
    return "\n".join(out)


def _paths(lines: list[str], code) -> str | None:
    rutas = [ln.strip() for ln in lines if ln.strip()]
    if len(rutas) < 40 or not all("/" in r or "." in r for r in rutas[:20]):
        return None
    por: OrderedDict[str, list[str]] = OrderedDict()
    for r in rutas:
        d, _, n = r.rstrip("/").rpartition("/")
        por.setdefault(d or ".", []).append(n)
    out = [f"{len(rutas)} entradas en {len(por)} carpeta(s)"]
    for d, v in por.items():
        out.append(f"{d}/ ({len(v)}): " + ", ".join(v[:10]) + (f" … (+{len(v) - 10})" if len(v) > 10 else ""))
    return "\n".join(out)


_INSTALL_NOISE = re.compile(r"^\s*(?:Collecting|Downloading|Using cached|Requirement already satisfied|Obtaining|Preparing metadata|"
                            r"Building wheel|Created wheel|Stored in directory|Installing build dependencies|Getting requirements|"
                            r"Compiling \S+ v|Downloaded \S+ v|Fresh \S+ v|Checking \S+ v|npm (?:http|timing|sill|verb)|added \d+ packages? in|"
                            r"Progress: resolved|Packages: \+|Already up to date|Fetching|Resolving|Linking dependencies|"
                            r"\s*[|/\\\-] )", re.I)


def _install(lines: list[str], code) -> str | None:
    utiles = [ln for ln in lines if ln.strip() and not _INSTALL_NOISE.match(ln)]
    quitadas = len([ln for ln in lines if ln.strip()]) - len(utiles)
    if quitadas < 5:
        return None
    return "\n".join(_cut(u) for u in utiles[-40:]) + f"\n[{quitadas} líneas de progreso/descarga omitidas]"


def _generic(lines: list[str], code) -> str | None:
    if len(lines) <= GENERIC_HEAD + GENERIC_TAIL + 10:
        return None
    medio = lines[GENERIC_HEAD:-GENERIC_TAIL]
    errores = _errors(medio)
    out = [_cut(x) for x in lines[:GENERIC_HEAD]]
    out.append(f"… [{len(medio)} líneas en medio omitidas" + (f"; {len(errores)} con error/aviso:]" if errores else "]"))
    out += [f"  {e}" for e in errores]
    out += [_cut(x) for x in lines[-GENERIC_TAIL:]]
    return "\n".join(out)


def _bin(tok: str) -> str:
    return os.path.basename(str(tok).replace("\\", "/")).lower().removesuffix(".exe")


def pick_filter(argv: list[str]):
    """(nombre, función) del filtro para un argv; ('generico', _generic) si no hay uno específico."""
    if not argv:
        return "generico", _generic
    b = _bin(argv[0])
    rest = [a for a in argv[1:] if not a.startswith("-")]
    if b in ("python", "python3", "py", "uv", "poetry", "pipx") and len(argv) > 2 and argv[1] == "-m":
        b, rest = _bin(argv[2]), [a for a in argv[3:] if not a.startswith("-")]
    elif b in ("npx", "pnpx", "bunx") and rest:
        b, rest = _bin(rest[0]), rest[1:]
    sub = rest[0] if rest else ""
    if b == "git":
        return {"status": ("git-status", _git_status), "diff": ("git-diff", _git_diff), "show": ("git-diff", _git_diff),
                "log": ("git-log", _git_log)}.get(sub) or (
            ("git-escritura", _git_write) if sub in ("add", "commit", "push", "pull", "fetch", "checkout", "switch", "merge", "rebase",
                                                       "stash", "tag", "clone") else ("generico", _generic))
    if b in ("pytest", "py.test", "vitest", "jest", "mocha", "unittest", "nose2", "tox", "nox", "ctest") \
            or (b in ("npm", "pnpm", "yarn", "bun") and sub in ("test", "t")) or (b in ("cargo", "go", "dotnet", "mvn", "gradle") and sub == "test"):
        return "tests", _tests
    if b in ("ruff", "flake8", "pylint", "mypy", "pyright", "eslint", "tsc", "golangci-lint", "shellcheck", "stylelint", "biome", "bandit") \
            or (b == "cargo" and sub == "clippy"):
        return "lint", _lint
    if b in ("grep", "rg", "ag", "ack", "findstr") or (b == "git" and sub == "grep"):
        return "busqueda", _grep
    if b in ("find", "fd", "tree", "ls", "dir"):
        return "listado", _paths
    if (b in ("pip", "pip3", "uv") and sub in ("install", "sync", "add")) or (b in ("npm", "pnpm", "yarn", "bun") and sub in ("install", "i", "ci", "add")) \
            or (b == "cargo" and sub in ("build", "install", "fetch")) or b in ("brew", "conda", "mamba", "poetry"):
        return "instalacion", _install
    return "generico", _generic


# ── punto de entrada ───────────────────────────────────────────────────────────────────────────────
def compress(argv: list[str], output: str, exit_code=None, *, can_archive: bool = True) -> Compressed:
    """Comprime la salida de un comando. Sin `can_archive` solo se aplica la limpieza sin pérdida."""
    raw = output or ""
    n = len(raw)
    if not enabled() or n < MIN_CHARS:
        return Compressed(raw, "ninguno", n, n, True)
    try:
        limpio = clean(raw)
        nombre, fn = pick_filter(list(argv or []))
        texto, perdida = limpio, False
        if can_archive:
            lines = limpio.split("\n")
            filtrado = fn(lines, exit_code)
            if filtrado is None and nombre != "generico":
                filtrado, nombre = _generic(lines, exit_code), "generico"
            if filtrado:
                if exit_code not in (0, None):                       # un fallo conserva sus líneas de error aunque el filtro no las viera
                    faltan = [e for e in _errors(lines) if e not in filtrado]
                    if faltan:
                        filtrado += "\nLíneas de error:\n" + "\n".join(faltan[:15])
                texto, perdida = filtrado, True
        else:
            nombre = "limpieza"
        if len(texto) > n * (1 - MIN_GAIN):
            if len(limpio) <= n * (1 - MIN_GAIN):
                return Compressed(limpio, "limpieza", n, len(limpio), True)
            return Compressed(raw, "ninguno", n, n, True)
        return Compressed(texto, nombre if perdida else "limpieza", n, len(texto), not perdida)
    except Exception:                                                # noqa: BLE001 — nunca bloquea: ante cualquier fallo, la salida tal cual
        return Compressed(raw, "ninguno", n, n, True)


# ── contabilidad (como `rtk gain`) ─────────────────────────────────────────────────────────────────
_LOCK = threading.Lock()
_GAIN: dict[str, dict[str, int]] = {}


def record(c: Compressed) -> None:
    if not c.changed:
        return
    with _LOCK:
        g = _GAIN.setdefault(c.filter, {"calls": 0, "raw_chars": 0, "out_chars": 0})
        g["calls"] += 1
        g["raw_chars"] += c.raw_chars
        g["out_chars"] += c.out_chars


def gain_report() -> dict:
    """Ahorro acumulado en este proceso: por filtro y total (tokens ≈ caracteres/4, la misma estimación que rtk; el % es lo fiable)."""
    with _LOCK:
        por = {k: dict(v) for k, v in _GAIN.items()}
    raw = sum(v["raw_chars"] for v in por.values())
    out = sum(v["out_chars"] for v in por.values())
    return {"by_filter": por, "raw_chars": raw, "out_chars": out, "saved_chars": raw - out,
            "saved_tokens_est": (raw - out) // 4, "saved_pct": round(100 * (raw - out) / raw, 1) if raw else 0.0}


def reset_gain() -> None:
    with _LOCK:
        _GAIN.clear()


def for_model(argv: list[str], output: str, exit_code, ctx, *, raw: bool = False) -> str:
    """Lo que ve el modelo: salida comprimida + aviso con el id de la completa (archivada sin secretos). Usado por run_command."""
    if raw or not enabled():
        return output
    from app.execution.tools import _archive                                # import tardío: tools importa este módulo indirectamente
    c = compress(argv, output, exit_code, can_archive=ctx is not None)
    if not c.changed:
        return output
    if c.lossless:
        record(c)
        return c.text
    rid = _archive(ctx, output)
    if not rid:                                                         # sin archivo no se pierde nada: solo la limpieza sin pérdida
        c = compress(argv, output, exit_code, can_archive=False)
        if c.changed:
            record(c)
        return c.text
    record(c)
    if ctx is not None:
        ctx.extra.setdefault("output_compress", []).append({"filter": c.filter, "raw": c.raw_chars, "out": c.out_chars, "id": rid})
    return (c.text + f"\n[salida compactada por Andromeda (filtro {c.filter}): {c.raw_chars} → {c.out_chars} caracteres. "
            f"Completa: read_tool_result(id=\"{rid}\"); o repite con raw: true]")
