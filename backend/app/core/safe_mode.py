"""core/safe_mode.py — CC-30: modo seguro / diagnóstico / restringido.

Equivalentes de Claude Code (`--safe-mode`, `--bare`, `/debug`):
  safe   (= `--safe-mode`, `--restricted`)  arranca SIN personalizaciones: ni hooks (usuario, internos de plugin), ni plugins, ni MCP, ni skills,
                                           ni instrucciones/reglas del repositorio o importadas, ni estilos ni subagentes de archivo.
  bare   (= `--bare`)                       sin hooks, plugins, MCP ni skills; las instrucciones se leen como siempre.
Se activa con `ANDROMEDA_SAFE_MODE=safe|bare|restricted` (lo fija el CLI con las banderas) o `activate()`. Es de SOLO ARRANQUE/PROCESO: ninguna
herramienta del agente ni mensaje puede cambiarlo; apagarlo exige reiniciar sin la bandera. No toca permisos: el modo seguro nunca los relaja.
`log()` guarda un registro SANEADO (sin valores de credencial ni cuerpos) para diagnóstico, y `banner()` da el texto que enseña la interfaz.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

ENV = "ANDROMEDA_SAFE_MODE"
LEVELS = {"safe": "safe", "restricted": "safe", "safe-mode": "safe", "1": "safe", "true": "safe", "bare": "bare"}
_OFF = {
    "safe": frozenset({"hooks", "plugins", "mcp", "skills", "instructions", "styles", "agents", "imported_rules"}),
    "bare": frozenset({"hooks", "plugins", "mcp", "skills"}),
}
FLAGS = {"--safe-mode": "safe", "--restricted": "safe", "--bare": "bare"}
_SECRETO = re.compile(r"(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{8,}|Bearer\s+\S{8,}|"
                      r"andromeda-mask-[0-9a-f]{24})", re.I)


def level() -> str | None:
    return LEVELS.get(os.environ.get(ENV, "").strip().lower())


def active() -> bool:
    return level() is not None


def blocks(category: str) -> bool:
    """¿Está desactivada esta categoría (hooks, plugins, mcp, skills, instructions, styles, agents, imported_rules)?"""
    lv = level()
    return lv is not None and category in _OFF[lv]


def disabled() -> list[str]:
    lv = level()
    return sorted(_OFF[lv]) if lv else []


def activate(lv: str = "safe") -> None:
    if lv not in _OFF:
        raise ValueError("nivel desconocido (safe|bare)")
    os.environ[ENV] = lv


def strip_flags(argv: list[str]) -> tuple[list[str], str | None]:
    """Quita `--safe-mode/--restricted/--bare` de argv y fija el entorno. Devuelve (argv limpio, nivel)."""
    out, lv = [], None
    for a in argv:
        if a in FLAGS:
            lv = FLAGS[a] if lv != "safe" else "safe"          # el más estricto gana
        else:
            out.append(a)
    if lv:
        activate(lv)
    return out, lv


def banner() -> dict | None:
    lv = level()
    if lv is None:
        return None
    return {"level": lv, "disabled": disabled(),
            "text": ("Modo seguro: se ha arrancado sin personalizaciones (" if lv == "safe" else "Modo mínimo (--bare): sin hooks, plugins, MCP ni skills (")
                    + ", ".join(disabled()) + "). Los permisos y el aislamiento no cambian. Reinicia sin la bandera para volver a la configuración normal."}


def sanitize(text: str) -> str:
    t = _SECRETO.sub("[REDACTADO]", str(text))
    try:
        from app.security.credentials import scrub
        t = scrub(t)
    except Exception:                                       # noqa: BLE001
        pass
    home = str(Path.home())
    return t.replace(home, "~")[:2000]


def log(data_dir, event: str, detail: str = "") -> Path | None:
    """Añade una línea saneada a `<datos>/safe-mode.log` (diagnóstico). Nunca rompe."""
    try:
        p = Path(data_dir) / "safe-mode.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {level() or '-'} {sanitize(event)[:80]} {sanitize(detail)}\n")
        return p
    except OSError:
        return None


class NoTrust:
    """Sustituto de TrustStore en modo seguro: ninguna carpeta es de confianza (no se cargan instrucciones, skills ni reglas del proyecto)."""
    def is_trusted(self, root) -> bool:
        return False
