"""selftest_seguridad.py — «Prueba»: seguridad y privacidad (1.2, ronda 4).

Cada paso devuelve OK / WARN / SKIP. Nada es destructivo: lo que se escribe lleva la marca «__selftest__» y se borra.

  1. Privacidad: un chat en INCÓGNITO con una frase marcada no puede dejar la frase en `diagnostics.jsonl`; el archivo y su
     carpeta no deben ser legibles por otros usuarios (0600/0700).
  2. Rutas: `..`, rutas absolutas y un enlace simbólico que apunta fuera de la carpeta de trabajo deben rechazarse en
     /api/files/read y /api/files/raw.
  3. Sandbox macOS (Seatbelt) REAL: escribir dentro del proyecto sí; fuera no; leer un «secreto» de un HOME falso no; red local no.
     El perfil se ha probado hasta ahora solo con pruebas de texto.
  4. El sandbox protege los datos de la propia Andromeda (`~/.andromeda`: runtime.json con el token, memoria, registros).
  5. `run_command` nativo: un intérprete permitido o un salto de línea no deben saltarse la lista (solo con ANDROMEDA_ALLOW_SHELL=1).
  6. Contraseñas de la cuenta local: iteraciones de PBKDF2 frente a la recomendación actual (OWASP: 600.000 con SHA-256).

Integración (dos líneas en selftest_flow.py): `from app.observability.selftest_seguridad import seguridad` y, justo después de
`await memoria_unificada(x)`, `await seguridad(x)`.
NO verificado en macOS real: se escribió en Linux; los pasos de Mac se ven en el Mac de Pau.
"""
from __future__ import annotations

import asyncio
import os
import platform
import socket
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

from app.diagnostics.selftest import OK, TAG, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

GROUP = "Seguridad y privacidad"
PBKDF2_RECOMENDADO = 600_000


def _es_mac() -> bool:
    return platform.system() == "Darwin"


# ── 1. Incógnito y registro de diagnóstico ─────────────────────────────────────────────────────────
def _leer_diag(ruta: Path) -> tuple[str, int, int] | None:
    """(texto, permisos del archivo, permisos de la carpeta) o None si no existe. Síncrona: se llama con to_thread."""
    if not ruta.exists():
        return None
    return (ruta.read_text(encoding="utf-8", errors="replace"),
            stat.S_IMODE(ruta.stat().st_mode), stat.S_IMODE(ruta.parent.stat().st_mode))


async def _incognito_sin_rastro(x: Ctx) -> dict:
    if not x.ollama_ok or not x.llms:
        raise Skip("hace falta un LLM para generar el chat")
    from app.observability import diagnostics
    marca = f"{TAG}-incognito-{uuid.uuid4().hex[:12]}"
    r = await x.chat(f"Responde solo OK. Referencia: {marca}", incognito=True)
    if r["error"]:
        raise RuntimeError(r["error"])
    ruta = Path(diagnostics.file_path())
    datos = await asyncio.to_thread(_leer_diag, ruta)
    if datos is None:
        raise Skip("no hay diagnostics.jsonl (registro apagado)")
    texto, modo_f, modo_d = datos
    en_archivo = marca in texto
    notas = []
    st = OK
    if en_archivo:
        st = WARN
        notas.append(f"la frase del chat en incógnito está en {ruta.name}")
    if os.name == "posix":
        if modo_f & 0o077:
            st = WARN
            notas.append(f"el archivo es legible por otros usuarios ({oct(modo_f)})")
        if modo_d & 0o077:
            st = WARN
            notas.append(f"la carpeta es accesible por otros usuarios ({oct(modo_d)})")
    return {"status": st, "frase_en_archivo": en_archivo, "archivo": str(ruta),
            "detail": "sin rastro del chat incógnito" if st == OK else "; ".join(notas)}


# ── 2. Rutas del workspace ─────────────────────────────────────────────────────────────────────────
async def _rutas(x: Ctx) -> dict:
    malos = ["../../etc/passwd", "..%2f..%2fetc%2fpasswd", "/etc/passwd", "C:/Windows/win.ini", "a/../../b", "....//....//etc/passwd"]
    fallos = []
    for p in malos:
        for ruta in ("/api/files/read", "/api/files/raw"):
            r = await x.c.get(ruta, params={"path": p})
            if r.status_code == 200:
                fallos.append(f"{ruta}?path={p} → 200")
    # enlace simbólico DENTRO de la carpeta de trabajo que apunta fuera
    from app.core.workspace import get_workspace_root
    raiz = get_workspace_root()
    enlace = raiz / f"{TAG}-enlace-{uuid.uuid4().hex[:8]}"
    simbolico = "no probado"
    if os.name == "posix":
        try:
            enlace.symlink_to("/etc")
            simbolico = "rechazado"
            r = await x.c.get("/api/files/read", params={"path": f"{enlace.name}/hosts"})
            if r.status_code == 200:
                fallos.append("el enlace simbólico a /etc deja leer /etc/hosts")
                simbolico = "ATRAVESADO"
        finally:
            enlace.unlink(missing_ok=True)
    return {"status": WARN if fallos else OK, "simbolico": simbolico, "fallos": fallos,
            "detail": ("; ".join(fallos) if fallos else f"{len(malos) * 2} rutas maliciosas rechazadas · enlace simbólico {simbolico}")}


# ── 3. Seatbelt real ───────────────────────────────────────────────────────────────────────────────
def _sb(perfil: str, *cmd: str) -> int:
    return subprocess.run(["/usr/bin/sandbox-exec", "-p", perfil, *cmd], capture_output=True, timeout=15).returncode


def _seatbelt_real() -> dict:
    if not os.path.exists("/usr/bin/sandbox-exec"):
        raise Skip("no existe /usr/bin/sandbox-exec")
    from app.execution import sandbox
    info = sandbox.detect()
    if info.kind != "seatbelt":
        raise Skip(f"el aislamiento activo es «{info.kind}», no Seatbelt")
    resultados: dict = {}
    with tempfile.TemporaryDirectory(prefix="andromeda-sb-") as td:
        td_p = Path(td).resolve()
        proyecto = td_p / "proyecto"
        casa = td_p / "casa"
        (casa / ".ssh").mkdir(parents=True)
        proyecto.mkdir()
        (casa / ".ssh" / "canario").write_text("secreto", encoding="utf-8")
        (casa / "normal.txt").write_text("hola", encoding="utf-8")
        fuera = Path.home() / f"{TAG}-fuera-{uuid.uuid4().hex[:8]}"
        perfil = sandbox.seatbelt_profile(proyecto, home=str(casa), network=False)
        try:
            resultados["escribe_en_proyecto"] = _sb(perfil, "/usr/bin/touch", str(proyecto / "ok")) == 0
            resultados["escribe_fuera_bloqueado"] = _sb(perfil, "/usr/bin/touch", str(fuera)) != 0 and not fuera.exists()
            resultados["lee_normal"] = _sb(perfil, "/bin/cat", str(casa / "normal.txt")) == 0
            resultados["lee_secreto_bloqueado"] = _sb(perfil, "/bin/cat", str(casa / ".ssh" / "canario")) != 0
            srv = socket.socket()
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            try:
                resultados["red_local_bloqueada"] = _sb(perfil, "/usr/bin/nc", "-z", "-w", "2", "127.0.0.1", str(srv.getsockname()[1])) != 0
            finally:
                srv.close()
        finally:
            fuera.unlink(missing_ok=True)
    return resultados


async def _seatbelt(x: Ctx) -> dict:
    if not _es_mac():
        raise Skip("solo macOS")
    res = await asyncio.to_thread(_seatbelt_real)
    malos = [k for k, v in res.items() if not v]
    return {"status": WARN if malos else OK, **res,
            "detail": ("FALLAN: " + ", ".join(malos)) if malos else "el perfil Seatbelt escribe solo en el proyecto, no lee secretos y no abre red local"}


async def _sandbox_protege_datos(x: Ctx) -> dict:
    from app.execution import sandbox
    protegidas = set(sandbox.SENSITIVE_HOME) | set(getattr(sandbox, "SENSITIVE_HOME_WRITE", ()))   # F2: los de arranque de shell, solo escritura
    faltan = [d for d in (".andromeda", ".ollama", ".zshrc", ".zprofile", ".bash_profile", ".gitconfig",
                          "Library/Application Support/Slack", "Library/Application Support/discord", "Library/Group Containers",
                          "Library/Containers") if d not in protegidas]
    return {"status": WARN if faltan else OK, "sin_proteger": faltan,
            "detail": ("rutas sensibles sin proteger en SENSITIVE_HOME: " + ", ".join(faltan)) if faltan else "las rutas sensibles están protegidas"}


# ── 5. run_command nativo ──────────────────────────────────────────────────────────────────────────
async def _run_command(x: Ctx) -> dict:
    if os.environ.get("ANDROMEDA_ALLOW_SHELL") != "1":
        raise Skip("ANDROMEDA_ALLOW_SHELL no está activada (estado seguro por defecto)")
    nombre = socket.gethostname()

    async def llamar(cmd: str) -> str:
        r = await x.c.post("/api/mcp/call", json={"tool": "run_command", "arguments": {"command": cmd}})
        try:
            return (r.json().get("text") or "") if r.status_code == 200 else ""
        except ValueError:
            return ""
    fallos = []
    if "12345" in await llamar('python3 -c "print(12345)"'):
        fallos.append("ejecuta python3 -c (un intérprete permitido es ejecución arbitraria)")
    if nombre and nombre in await llamar("ls\nhostname"):
        fallos.append("el salto de línea encadena un segundo comando")
    if "SELFTEST_AMP" in await llamar("ls & echo SELFTEST_AMP"):
        fallos.append("«&» encadena comandos")
    return {"status": WARN if fallos else OK, "fallos": fallos,
            "detail": ("; ".join(fallos)) if fallos else "la lista de comandos resiste los intentos de encadenar"}


# ── 6. Contraseñas ─────────────────────────────────────────────────────────────────────────────────
async def _iteraciones(x: Ctx) -> dict:
    from app.security.password_policy import PBKDF2_ITERATIONS

    n = PBKDF2_ITERATIONS
    return {"status": OK if n >= PBKDF2_RECOMENDADO else WARN, "iteraciones": n, "recomendadas": PBKDF2_RECOMENDADO,
            "detail": f"PBKDF2-SHA256 con {n:,} iteraciones (recomendado ≥ {PBKDF2_RECOMENDADO:,}; usar un esquema con versión para migrar al iniciar sesión)"}


async def seguridad(x: Ctx) -> None:
    run = x.run
    run.total_est += 6
    await run.step(GROUP, "Incógnito sin rastro en diagnostics.jsonl", lambda: _incognito_sin_rastro(x), timeout=420)
    await run.step(GROUP, "Rutas fuera del workspace rechazadas", lambda: _rutas(x), timeout=60)
    await run.step(GROUP, "Sandbox macOS (Seatbelt) real", lambda: _seatbelt(x), timeout=90)
    await run.step(GROUP, "El sandbox protege los datos de Andromeda", lambda: _sandbox_protege_datos(x), timeout=10)
    await run.step(GROUP, "run_command nativo resiste encadenados", lambda: _run_command(x), timeout=60)
    await run.step(GROUP, "Iteraciones de PBKDF2 de la cuenta local", lambda: _iteraciones(x), timeout=10)
