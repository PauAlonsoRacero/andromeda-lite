"""setup_wizard.py — NEW-50: asistente ÚNICO de instalación de modelos y herramientas, con registro para desinstalar.

Reutiliza lo que ya existe: detector de hardware y diagnóstico (core/diagnosis), recomendador (core/model_recommend), descargas de
modelos de Ollama (core/model_pulls, con netpolicy y verificación sha256 de cada capa por Ollama), instalación de intérpretes con el
gestor de paquetes del sistema (core/lang_install: solo winget/brew, nunca sudo ni scripts) y conexión de servidores MCP ya declarados
(mcp.manager). El asistente solo ORQUESTA:
  1. `detect` — hardware, modelos instalados y si Ollama responde (solo lectura).
  2. `plan`   — pasos con su coste en disco y RAM (estimado, con su fuente), la ORDEN EXACTA que se ejecutará y una huella.
                Tipos cerrados: model | package | mcp. No hay «ejecutar script»: nada ajeno corre sin revisión.
  3. `run`    — ejecuta en orden SOLO los pasos cuya huella aprobó el usuario; sin aprobación no se descarga ni instala nada.
                Cancelar detiene el paso en curso (su ejecutor lo corta) y no empieza los siguientes: lo terminado queda registrado
                y lo cortado NO (para Ollama, lo bajado a medias queda en su caché pero el modelo no aparece instalado: estado
                coherente, no roto).
  4. `uninstall` — deshace lo registrado, en orden inverso, con su propia orden mostrada y aprobada.
Registro en `<datos>/install_log.json` (escritura atómica): qué se instaló, cuándo, con qué orden, integridad comprobada y cómo se
deshace. En las pruebas, los ejecutores son simulados.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import threading
import time
import uuid
from pathlib import Path

LOG = "install_log.json"
KINDS = ("model", "package", "mcp")
_MODEL = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}(:[A-Za-z0-9._-]{1,40})?(/[a-z0-9._-]{1,80})?$")
_PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,80}$")
_LOCK = threading.Lock()
_WIZ: dict[str, dict] = {}


class WizardError(ValueError):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _fp(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:24]


def commands(kind: str, target: str, pm: str = "") -> tuple[str, str]:
    """(orden de instalación, orden de desinstalación) tal como se mostrarán. Solo destinos validados: nada de texto libre."""
    if kind == "model":
        if not _MODEL.match(target):
            raise WizardError("err.setup_bad_target")
        return f"ollama pull {target}", f"ollama rm {target}"
    if kind == "package":
        from app.core.lang_install import build_command
        if not _PKG.match(target):
            raise WizardError("err.setup_bad_target")
        try:
            inst = build_command(pm, target)
        except ValueError as exc:
            raise WizardError("err.setup_no_pm") from exc
        des = ["winget", "uninstall", "-e", "--id", target] if pm == "winget" else ["brew", "uninstall", target]
        return " ".join(inst), " ".join(des)
    if kind == "mcp":
        if not _PKG.match(target):
            raise WizardError("err.setup_bad_target")
        return f"conectar el servidor MCP declarado «{target}»", f"desconectar el servidor MCP «{target}»"
    raise WizardError("err.setup_bad_kind")


def detect(hw=None, tags: dict | None = None) -> dict:
    from app.core import diagnosis
    modelos = sorted(m.get("name", "") for m in (tags or {}).get("models", []) if m.get("name"))
    return {"hardware": diagnosis.hardware(hw), "ollama": "ok" if tags is not None else "down", "installed_models": modelos}


def suggest(memory_gb: float, installed: list[str] | None = None) -> list[dict]:
    """Recomendaciones del recomendador existente, con su coste (estimado) en disco y RAM."""
    from app.models.recommend import recommend
    rec = recommend(memory_gb, installed=set(installed or ()))
    vistos, out = set(), []
    for lista in rec["categories"].values():
        for m in lista:
            if m["name"] in vistos:
                continue
            vistos.add(m["name"])
            out.append({"kind": "model", "target": m["name"], "installed": m["installed"],
                        "cost": {"disk_gb": m["size_gb"], "ram_gb": (m.get("requirements") or {}).get("memory_gb"), "source": "estimated"}})
    return out


def plan(steps: list[dict]) -> dict:
    if not isinstance(steps, list) or not steps or len(steps) > 10:
        raise WizardError("err.setup_bad_plan")
    out = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict) or s.get("kind") not in KINDS:
            raise WizardError("err.setup_bad_kind")
        target, pm = str(s.get("target") or "").strip(), str(s.get("pm") or "")
        inst, des = commands(s["kind"], target, pm)
        cost = s.get("cost") if isinstance(s.get("cost"), dict) else {"disk_gb": None, "ram_gb": None, "source": "unknown"}
        step = {"n": i + 1, "kind": s["kind"], "target": target, "pm": pm, "command": inst, "undo": des,
                "integrity": {"model": "sha256 de cada capa (Ollama)", "package": "firma del gestor de paquetes",
                              "mcp": "huella de herramientas (revisión MCP)"}[s["kind"]],
                "cost": cost, "status": "pending"}
        step["fingerprint"] = _fp({k: step[k] for k in ("kind", "target", "pm", "command")})
        out.append(step)
    wid = uuid.uuid4().hex[:12]
    w = {"id": wid, "status": "planned", "steps": out, "created": time.time(), "cancel": False}
    with _LOCK:
        _WIZ[wid] = w
        for k in [k for k, v in sorted(_WIZ.items(), key=lambda kv: kv[1]["created"])][:-20]:
            _WIZ.pop(k, None)
    return public(w)


def public(w: dict) -> dict:
    return {k: v for k, v in w.items() if k not in ("cancel", "_task")}


def get(wid: str) -> dict | None:
    w = _WIZ.get(wid)
    return public(w) if w else None


def _log_path(data_dir) -> Path:
    if data_dir is None:
        from app.platform_support import paths
        data_dir = paths.data_dir()
    return Path(data_dir) / LOG


def read_log(data_dir=None) -> list[dict]:
    try:
        d = json.loads(_log_path(data_dir).read_text(encoding="utf-8"))
        return d.get("entries", []) if isinstance(d, dict) else []
    except (OSError, ValueError):
        return []


def _write_log(entries: list[dict], data_dir=None) -> None:
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(_log_path(data_dir), {"entries": entries[-500:]})


async def run(wid: str, approved: list[str], executors: dict, data_dir=None) -> dict:
    """Ejecuta los pasos aprobados. `executors[kind]["install"](step, should_cancel) -> {"ok", "detail", "integrity_ok"}`."""
    w = _WIZ.get(wid)
    if w is None:
        raise WizardError("err.setup_not_found")
    if w["status"] not in ("planned", "partial"):
        raise WizardError("err.setup_busy")
    ok_fps = set(approved or [])
    pendientes = [s for s in w["steps"] if s["status"] == "pending"]
    if not pendientes or not all(s["fingerprint"] in ok_fps for s in pendientes):
        raise WizardError("err.setup_not_approved")                # todo o nada: ningún paso sin su aprobación
    w["status"], w["cancel"] = "running", False
    for s in pendientes:
        if w["cancel"]:
            break
        s["status"] = "running"
        try:
            r = await executors[s["kind"]]["install"](s, lambda: w["cancel"])
        except asyncio.CancelledError:
            r = {"ok": False, "cancelled": True}
        except Exception as exc:                                       # noqa: BLE001
            r = {"ok": False, "detail": type(exc).__name__}
        if r.get("cancelled") or w["cancel"]:
            s["status"] = "cancelled"
            w["cancel"] = True
            break
        if not r.get("ok") or r.get("integrity_ok") is False:
            s["status"], s["detail"] = "error", str(r.get("detail") or "integridad no verificada")[:200]
            break
        s["status"] = "done"
        with _LOCK:
            entries = read_log(data_dir)
            entries.append({"id": uuid.uuid4().hex[:12], "wizard": wid, "kind": s["kind"], "target": s["target"], "pm": s["pm"],
                            "command": s["command"], "undo": s["undo"], "integrity": s["integrity"], "ts": time.time(),
                            "removed": False})
            _write_log(entries, data_dir)
    estados = [s["status"] for s in w["steps"]]
    w["status"] = ("done" if all(e == "done" for e in estados) else "cancelled" if "cancelled" in estados
                   else "error" if "error" in estados else "partial")
    for s in w["steps"]:                                               # lo no empezado vuelve a «pendiente» (se puede reanudar)
        if s["status"] == "cancelled":
            s["status"] = "pending"
    if w["status"] == "cancelled":
        w["status"] = "partial" if any(e == "done" for e in estados) else "planned"
        w["cancelled"] = True
    return public(w)


def cancel(wid: str) -> bool:
    w = _WIZ.get(wid)
    if w is None or w["status"] != "running":
        return False
    w["cancel"] = True
    return True


def uninstall_plan(data_dir=None, wizard: str | None = None) -> list[dict]:
    out = []
    for e in reversed(read_log(data_dir)):
        if e.get("removed") or (wizard and e.get("wizard") != wizard):
            continue
        out.append({"id": e["id"], "kind": e["kind"], "target": e["target"], "command": e["undo"],
                    "fingerprint": _fp({"id": e["id"], "undo": e["undo"]})})
    return out


async def uninstall(approved: list[str], executors: dict, data_dir=None, wizard: str | None = None) -> dict:
    """Deshace lo registrado (orden inverso), solo las entradas cuya huella de desinstalación se aprobó."""
    plan_ = uninstall_plan(data_dir, wizard)
    ok_fps = set(approved or [])
    hechos, fallos = [], []
    for p in plan_:
        if p["fingerprint"] not in ok_fps:
            continue
        try:
            r = await executors[p["kind"]]["uninstall"](p)
        except Exception as exc:                                       # noqa: BLE001
            r = {"ok": False, "detail": type(exc).__name__}
        if not r.get("ok"):
            fallos.append(p["id"])
            continue
        with _LOCK:
            entries = read_log(data_dir)
            for e in entries:
                if e["id"] == p["id"]:
                    e["removed"], e["removed_ts"] = True, time.time()
            _write_log(entries, data_dir)
        hechos.append(p["id"])
    return {"removed": hechos, "failed": fallos}


# ── ejecutores reales (los usa la ruta; en las pruebas se simulan) ─────────────────────────────────
def real_executors(app) -> dict:
    base = lambda: app.state.settings.ollama_base_url.rstrip("/")   # noqa: E731

    async def model_install(step, should_cancel):
        from app.core import model_pulls
        job, _ = model_pulls.start(step["target"], base())
        while job.status not in model_pulls.TERMINAL:
            if should_cancel():
                model_pulls.cancel(job.id)
                return {"ok": False, "cancelled": True}
            await asyncio.sleep(0.5)
        return {"ok": job.status == "done", "integrity_ok": job.status == "done", "detail": job.error_key or job.status}

    async def model_uninstall(p):
        import httpx
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as c:
            r = await c.request("DELETE", f"{base()}/api/delete", json={"name": p["target"]})
        return {"ok": r.status_code in (200, 404)}

    async def pkg_install(step, should_cancel):
        from app.core import lang_install as li
        job = li.new_job(step["target"], step["pm"], "")
        t = asyncio.ensure_future(li.run_job(job, li.build_command(step["pm"], step["target"])))
        while not t.done():
            if should_cancel():
                li.cancel(job)
                return {"ok": False, "cancelled": True}
            await asyncio.sleep(0.5)
        return {"ok": getattr(job, "status", "") == "done", "detail": getattr(job, "status", "")}

    async def pkg_uninstall(p):
        from app.core import lang_install as li                     # mismo ejecutor que la instalación (gestor del sistema)
        job = li.new_job(p["target"], "", "")
        await li.run_job(job, p["command"].split())
        return {"ok": getattr(job, "status", "") == "done"}

    async def mcp_install(step, should_cancel):
        mgr = getattr(app.state, "mcp_manager", None)
        if mgr is None:
            return {"ok": False, "detail": "sin gestor MCP"}
        r = await mgr.connect_one(step["target"])
        return {"ok": bool(r.get("connected")), "detail": r.get("error") or ""}

    async def mcp_uninstall(p):
        mgr = getattr(app.state, "mcp_manager", None)
        if mgr is None:
            return {"ok": False}
        await mgr.disconnect_one(p["target"])
        return {"ok": True}

    return {"model": {"install": model_install, "uninstall": model_uninstall},
            "package": {"install": pkg_install, "uninstall": pkg_uninstall},
            "mcp": {"install": mcp_install, "uninstall": mcp_uninstall}}


# ── PMN-032: onboarding por objetivo, estado de funciones y demo de memoria (solo DESCRIBE: no concede ni cambia nada) ─────────────────
PRESET_FLAGS = ("filesystem", "network", "autostart", "shell", "approvals_off")          # lo que ningún preset puede activar
PRESETS = [
    {"id": "isolated", "mode": "project", "memory": "normal", "scope": "project_only", "section": "memory"},
    {"id": "global", "mode": "project", "memory": "normal", "scope": "project_and_global", "section": "memory"},
    {"id": "chat", "mode": "chat", "memory": "history_no_memory", "scope": "none", "section": "memory"},
    {"id": "coordinate", "mode": "project", "memory": "read_only", "scope": "project_only", "section": "general"},
    {"id": "code", "mode": "code", "memory": "read_only", "scope": "project_only", "section": "general"},
]
ORIENTATION = ["data", "review", "approval", "suspend"]            # las cuatro explicaciones que acompañan a cada objetivo
# estado: roadmap < implemented < wired < tested (simulado). `real_os` = verificado en macOS/Windows reales: SIEMPRE False hasta correr la campaña.
FEATURES = [
    {"id": "memory_review", "state": "tested", "code": ["backend/app/memory/consolidation_job.py", "backend/app/memory/review.py"],
     "wiring": ["backend/app/routes/memory_review.py"], "tests": ["tests/test_pmn002_revision_visible.py"]},
    {"id": "memory_policy", "state": "implemented", "code": ["backend/app/memory/policy.py"], "wiring": [], "tests": ["tests/test_pmn006_politica_memoria.py"]},
    {"id": "commands_keymap", "state": "wired", "code": ["frontend/src/services/commands.js", "frontend/src/services/keymap.js"],
     "wiring": ["frontend/src/App.jsx"], "tests": []},
    {"id": "power_policy", "state": "tested", "code": ["backend/app/core/power_policy.py"], "wiring": ["backend/app/core/resource_budget.py",
     "backend/app/routes/diagnostics.py"], "tests": ["tests/test_pmn025_energia.py"]},
    {"id": "appearance_prefs", "state": "tested", "code": ["frontend/src/services/display.js", "frontend/src/stores/syspref.js"],
     "wiring": ["frontend/src/App.jsx"], "tests": ["frontend/test/pmn027_preferencias_pantalla.test.mjs"]},
    {"id": "screen_reader", "state": "tested", "code": ["frontend/src/services/announce.js"], "wiring": ["frontend/src/components/LiveRegion.jsx"],
     "tests": ["frontend/test/pmn028_anuncios.test.mjs"]},
    {"id": "compat_panel", "state": "tested", "code": ["backend/app/core/compat_report.py", "frontend/src/services/compat.js"],
     "wiring": ["backend/app/routes/diagnostics.py", "frontend/src/components/PmnHub.jsx"], "tests": ["tests/test_pmn031_compat.py"]},
    {"id": "coordinator", "state": "implemented", "code": ["backend/app/core/coordinator/coordinator.py"], "wiring": [], "tests": ["tests/test_pmn011_coordinador.py"]},
    {"id": "native_menus", "state": "roadmap", "code": [], "wiring": [], "tests": []},
    {"id": "notifications", "state": "roadmap", "code": [], "wiring": [], "tests": []},
    {"id": "global_hotkey", "state": "roadmap", "code": [], "wiring": [], "tests": []},
]
STATES = ("roadmap", "implemented", "wired", "tested")


def onboarding() -> dict:
    """Presets de objetivo + orientación + estado de funciones. Datos neutros (claves i18n las pone la interfaz). Ningún preset
    activa nada de PRESET_FLAGS: elegir un objetivo no escribe ajustes ni concede archivos, red, arranque o shell."""
    return {"presets": [{**p, "grants": []} for p in PRESETS], "orientation": list(ORIENTATION),
            "features": [{"id": f["id"], "state": f["state"], "real_os": False} for f in FEATURES], "preset_flags_never": list(PRESET_FLAGS)}


def demo_memory_script() -> list[dict]:
    """Guion de la demo SINTÉTICA de memoria (la ejecuta la interfaz en memoria local; no toca la memoria real)."""
    return [{"op": "remember", "fact": "v1"}, {"op": "correct", "index": 0, "fact": "v2"}, {"op": "ask", "mode": "current"},
            {"op": "ask", "mode": "previous"}, {"op": "forget", "index": 0}, {"op": "ask", "mode": "current"}]
