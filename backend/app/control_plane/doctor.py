"""core/doctor.py — NEW-67: diagnóstico y reparación GUIADA de la instalación.

Amplía el diagnóstico P75 (core/diagnosis.py: hardware, disco, permisos, modelos, diferencias pedido/efectivo) con comprobaciones de
instalación, todas de SOLO LECTURA:
  · config      — cada `*.json` de la carpeta de datos se puede leer (un JSON corrupto rompe ajustes, tareas, ganchos…).
  · runtime     — `runtime.json` huérfano (su proceso ya no vive): el CLI y la extensión apuntarían a un puerto muerto.
  · port        — el puerto publicado responde o está libre.
  · folders     — subcarpetas de datos escribibles (backups, versions, workflows…).
  · databases   — `PRAGMA quick_check` en modo solo lectura de cada `*.db`; versión de esquema (user_version).
  · plugins     — manifiestos de plugins/skills de usuario legibles.
  · secrets     — dónde se guardan las claves (llavero o archivo) y si el llavero falló.
  · backups     — copias de seguridad y copias previas a migración disponibles.
  · update      — arranque correcto registrado (`last_good.json`) frente a la versión actual y modo solo lectura (migración fallida).
Cada problema trae una CORRECCIÓN con vista previa (operaciones exactas) y `confirm` (huella de esas operaciones). `apply` exige esa
huella; nada se borra: lo sustituido se APARTA (`<nombre>.doctor-<ts>-<id>`) y queda un diario `doctor/undo-<id>.json` para deshacer.
Tras una actualización fallida (solo lectura por migración) ofrece restaurar las bases de datos desde la copia previa a la migración
(la última que funcionaba), apartando antes las actuales: no se pierden datos. El binario de la app no se reinstala desde aquí: el
actualizador solo verifica (update_verify); se indica la versión que funcionaba para reinstalarla a mano.
`shareable()` devuelve el informe saneado (sin secretos ni rutas personales: solo nombres relativos a la carpeta de datos).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
import uuid
from pathlib import Path

LAST_GOOD = "last_good.json"
UNDO_DIR = "doctor"
_SKIP_JSON = {"runtime.json", "session.json"}          # efímeros: los trata la comprobación de runtime
_DATA_SUBDIRS = ("backups", "versions", "workflows", "doctor")


def _rel(dd: Path, p: Path) -> str:
    try:
        return p.relative_to(dd).as_posix()
    except ValueError:
        return p.name


def _fp(ops: list[dict]) -> str:
    return hashlib.sha256(json.dumps(ops, sort_keys=True).encode()).hexdigest()[:24]


def _fix(fid: str, ops: list[dict], text: str) -> dict:
    return {"id": fid, "ops": ops, "text": text, "confirm": _fp(ops), "reversible": True}


def _chk(cid: str, status: str, msg: str, fix: dict | None = None, **extra) -> dict:
    return {"id": cid, "status": status, "msg": msg, **({"fix": fix} if fix else {}), **extra}


# ── comprobaciones (solo lectura) ─────────────────────────────────────────────────────────────────
def _config(dd: Path, ts: int) -> list[dict]:
    out = []
    for p in sorted(dd.glob("*.json")):
        if p.name in _SKIP_JSON or p.name == LAST_GOOD:
            continue
        try:
            json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            ops = [{"op": "move", "src": p.name, "dst": f"{p.name}.doctor"}]
            bak = p.with_name(p.name + ".bak")
            if bak.is_file():
                ops.append({"op": "copy", "src": bak.name, "dst": p.name})
            out.append(_chk(f"config:{p.name}", "fail", f"{p.name} no se puede leer (JSON dañado)",
                            _fix(f"config:{p.name}", ops, "Apartar el archivo dañado" + (" y recuperar su copia .bak" if len(ops) > 1
                                 else "; Andromeda lo recreará con valores por defecto"))))
    if not out:
        out.append(_chk("config", "ok", "Archivos de configuración legibles"))
    return out


def _runtime(dd: Path, ts: int) -> list[dict]:
    from app.cli_session import RUNTIME_FILE, pid_alive
    p = dd / RUNTIME_FILE
    if not p.is_file():
        return [_chk("runtime", "ok", "Sin servicio publicado (o lo publica este proceso al arrancar)")]
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    if info.get("pid") and pid_alive(info.get("pid")):
        port = info.get("port")
        return [_chk("runtime", "ok", "Servicio publicado y vivo"), _port(int(port)) if port else _chk("port", "warn", "Sin puerto")]
    ops = [{"op": "move", "src": RUNTIME_FILE, "dst": f"{RUNTIME_FILE}.doctor"}]
    return [_chk("runtime", "warn", "runtime.json huérfano: su proceso ya no existe",
                 _fix("runtime", ops, "Apartar runtime.json para que el CLI no apunte a un puerto muerto"))]


def _port(port: int) -> dict:
    import socket
    with socket.socket() as s:
        s.settimeout(0.5)
        ocupado = s.connect_ex(("127.0.0.1", port)) == 0
    return _chk("port", "ok", f"Puerto {port} {'en uso por el servicio' if ocupado else 'libre'}")


def _folders(dd: Path) -> list[dict]:
    malos = []
    for sub in _DATA_SUBDIRS:
        d = dd / sub
        if d.exists() and not os.access(d, os.W_OK):
            malos.append(sub)
    if malos:
        return [_chk("folders", "fail", f"Sin permiso de escritura en: {', '.join(malos)}", hint="Revisa los permisos de esas carpetas")]
    return [_chk("folders", "ok", "Carpetas de datos escribibles")]


def _databases(dd: Path) -> list[dict]:
    out = []
    for p in sorted(dd.glob("*.db")):
        try:
            con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2)     # open_db-ok: solo lectura para diagnosticar
            try:
                r = con.execute("PRAGMA quick_check").fetchone()
                v = con.execute("PRAGMA user_version").fetchone()[0]
            finally:
                con.close()
            ok = bool(r) and r[0] == "ok"
            out.append(_chk(f"db:{p.name}", "ok" if ok else "fail", f"{p.name}: {'íntegra' if ok else 'dañada'} (esquema v{v})"))
        except sqlite3.Error as exc:
            out.append(_chk(f"db:{p.name}", "fail", f"{p.name}: no se puede abrir ({type(exc).__name__})"))
    return out or [_chk("databases", "ok", "Sin bases de datos todavía")]


def _plugins(dd: Path) -> list[dict]:
    malos = []
    for base in (dd / "plugins", dd / "skills"):
        if not base.is_dir():
            continue
        for man in list(base.glob("*/plugin.json")) + list(base.glob("*/.claude-plugin/plugin.json")):
            try:
                json.loads(man.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                malos.append(_rel(dd, man))
        for sk in base.glob("*/SKILL.md"):
            try:
                sk.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                malos.append(_rel(dd, sk))
    if malos:
        return [_chk("plugins", "warn", f"Componentes ilegibles: {', '.join(malos[:5])}", hint="Reinstálalos desde Personalizar")]
    return [_chk("plugins", "ok", "Plugins y skills de usuario legibles")]


def _secrets() -> list[dict]:
    try:
        from app.security import secrets_store
        pr = secrets_store.protection()
    except Exception:                                                  # noqa: BLE001
        return [_chk("secrets", "warn", "No se pudo consultar el almacén de claves")]
    if pr.get("problem"):
        return [_chk("secrets", "warn", "El llavero del sistema falló; las claves están en el archivo local", mode=pr.get("mode"))]
    return [_chk("secrets", "ok", f"Claves en: {pr.get('mode')}", mode=pr.get("mode"))]


def migration_backups(dd: Path) -> list[Path]:
    """Carpetas `backups/<fecha>-v<N>/` que deja el runner de migraciones antes de tocar una base (más reciente primero)."""
    b = dd / "backups"
    if not b.is_dir():
        return []
    return sorted((d for d in b.iterdir() if d.is_dir() and "-v" in d.name and any(d.glob("*.db"))), key=lambda d: d.name, reverse=True)


def _backups(dd: Path) -> list[dict]:
    b = dd / "backups"
    zips = sorted(b.glob("*.zip")) if b.is_dir() else []
    mig = migration_backups(dd)
    if not zips and not mig:
        return [_chk("backups", "warn", "No hay copias de seguridad", hint="Haz una copia desde Ajustes → Copias")]
    return [_chk("backups", "ok", f"{len(zips)} copias completas, {len(mig)} copias previas a migración")]


def _update(dd: Path, version: str, read_only: str | None, ts: int) -> list[dict]:
    try:
        lg = json.loads((dd / LAST_GOOD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lg = {}
    if not read_only:
        return [_chk("update", "ok", f"Arranque correcto ({version or '?'})", last_good=lg.get("version"))]
    mig = migration_backups(dd)
    fix = None
    if mig:
        ops = []
        for bk in sorted(mig[0].glob("*.db")):
            for extra in ("-wal", "-shm"):                     # el diario WAL de la base actual no vale para la restaurada
                if (dd / (bk.name + extra)).exists():
                    ops.append({"op": "move", "src": bk.name + extra, "dst": f"{bk.name}{extra}.doctor"})
            if (dd / bk.name).exists():
                ops.append({"op": "move", "src": bk.name, "dst": f"{bk.name}.doctor"})
            ops.append({"op": "copy", "src": _rel(dd, bk), "dst": bk.name})
        fix = _fix("update:restore", ops, "Restaurar las bases de datos de la copia previa a la migración (las actuales se apartan, no se borran)")
        fix["restart_required"] = True
    return [_chk("update", "fail", "La actualización dejó los datos en solo lectura (migración fallida)", fix,
                 last_good=lg.get("version"),
                 hint=(f"Si sigue fallando, reinstala la versión {lg['version']}, la última que arrancó bien" if lg.get("version") else ""))]


def _install_tx(dd: Path) -> list[dict]:
    """AD4 IN: integridad de lo instalado (`install_manifest.doctor`, solo lectura). Sin carpeta `install_tx` no hay nada que comprobar."""
    sd = dd / "install_tx"
    if not sd.is_dir():
        return []
    try:
        from app.data import install_manifest as im
        rep = im.doctor(state_dir=sd)
    except Exception:                                                  # noqa: BLE001 — una comprobación opcional nunca rompe el doctor
        return [_chk("install_tx", "warn", "No se pudo comprobar lo instalado")]
    if rep.get("ok"):
        return [_chk("install_tx", "ok", f"{rep.get('installs', 0)} instalaciones íntegras")]
    return [_chk("install_tx", "warn", f"{len(rep.get('issues', []))} incidencias en lo instalado", counts=rep.get("counts"),
                 issues=rep.get("issues", [])[:50], hint="Revisa Ajustes → Instalado antes de actualizar o desinstalar")]


def _code_index(dd: Path) -> list[dict]:
    """IX: archivos de código no analizables. EXPERIMENTAL y apagado de serie: sin `ANDROMEDA_CODE_INDEX` no abre nada.
    Solo índices ya existentes con el esquema vigente (no crea ni migra ninguno)."""
    try:
        from app.code import index_store as ix
        from app.data.db import open_read_only
        if not ix.enabled():
            return []
        dbs = sorted((dd / "code_index").glob("*.db")) if (dd / "code_index").is_dir() else []
        merged: dict[str, dict] = {}
        for db in dbs:
            con = open_read_only(db)
            try:
                ok = con.execute("PRAGMA user_version").fetchone()[0] == ix.SCHEMA_VERSION
            finally:
                con.close()
            if not ok:
                continue
            idx = ix.CodeIndex(dd, db_path=db)
            try:
                for c in ix.doctor_checks(idx):
                    m = merged.setdefault(c["id"], {**c, "files": []})
                    m["files"] = (m["files"] + c.get("files", []))[:50]
                    if c["status"] != "ok":
                        m["status"] = c["status"]
            finally:
                idx.close()
        return [_chk(c["id"], c["status"], c["msg"], files=c["files"]) for c in merged.values()]
    except Exception:                                                  # noqa: BLE001
        return [_chk("code_index", "warn", "No se pudo comprobar el índice de código")]


def run(data_dir, *, version: str = "", read_only: str | None = None, now: int | None = None) -> dict:
    dd = Path(data_dir)
    ts = int(now if now is not None else time.time())
    checks = (_config(dd, ts) + _runtime(dd, ts) + _folders(dd) + _databases(dd) + _plugins(dd) + _secrets() + _backups(dd)
              + _update(dd, version, read_only, ts) + _install_tx(dd) + _code_index(dd))
    return {"ts": ts, "checks": checks, "fixes": [c["fix"] for c in checks if c.get("fix")],
            "summary": {s: sum(1 for c in checks if c["status"] == s) for s in ("ok", "warn", "fail")}}


# ── aplicar y deshacer ───────────────────────────────────────────────────────────────────────────
class DoctorError(Exception):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _inside(dd: Path, rel: str) -> Path:
    p = (dd / rel).resolve()
    if p != dd.resolve() and dd.resolve() not in p.parents:
        raise DoctorError("err.doctor_bad_path")
    return p


def _copy(src: Path, dst: Path) -> None:
    from app.platform_support.fsutil import atomic_write_bytes
    atomic_write_bytes(dst, src.read_bytes())


def apply(data_dir, fix_id: str, confirm: str, *, version: str = "", read_only: str | None = None) -> dict:
    """Aplica la corrección `fix_id` tal como se mostró (misma huella). Ninguna operación borra: mover = apartar."""
    dd = Path(data_dir)
    fix = next((f for f in run(dd, version=version, read_only=read_only)["fixes"] if f["id"] == fix_id), None)
    if fix is None:
        raise DoctorError("err.doctor_no_fix")
    if not isinstance(confirm, str) or confirm != fix["confirm"]:
        raise DoctorError("err.doctor_confirm")               # lo que se aplicaría ya no es lo que se mostró
    stamp = f"-{int(time.time())}-{uuid.uuid4().hex[:4]}"
    fix = {**fix, "ops": [{**o, "dst": o["dst"] + stamp} if o["dst"].endswith(".doctor") else o for o in fix["ops"]]}
    done = []
    try:
        for o in fix["ops"]:
            src, dst = _inside(dd, o["src"]), _inside(dd, o["dst"])
            if dst.exists():
                raise DoctorError("err.doctor_exists")
            if o["op"] == "move":
                os.replace(src, dst)
            else:
                _copy(src, dst)
            done.append(o)
    except (OSError, DoctorError) as exc:
        _revert(dd, done)
        raise exc if isinstance(exc, DoctorError) else DoctorError("err.doctor_failed") from exc
    aid = uuid.uuid4().hex[:12]
    from app.platform_support.fsutil import atomic_write_json
    (dd / UNDO_DIR).mkdir(parents=True, exist_ok=True)
    atomic_write_json(dd / UNDO_DIR / f"undo-{aid}.json", {"id": aid, "fix": fix_id, "ops": done, "ts": time.time()})
    return {"applied": fix_id, "undo_id": aid, "ops": done}


def _revert(dd: Path, ops: list[dict]) -> list[str]:
    hechos = []
    for o in reversed(ops):
        src, dst = _inside(dd, o["src"]), _inside(dd, o["dst"])
        if o["op"] == "move":
            if dst.exists() and not src.exists():
                os.replace(dst, src)
                hechos.append(o["src"])
        else:                                                       # la copia se aparta (no se borra) al deshacer
            if dst.exists():
                os.replace(dst, dst.with_name(dst.name + f".undone-{int(time.time())}"))
                hechos.append(o["dst"])
    return hechos


def undo(data_dir, undo_id: str) -> dict:
    dd = Path(data_dir)
    if not undo_id.isalnum():
        raise DoctorError("err.doctor_no_undo")
    j = dd / UNDO_DIR / f"undo-{undo_id}.json"
    try:
        rec = json.loads(j.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DoctorError("err.doctor_no_undo") from exc
    if rec.get("undone"):
        raise DoctorError("err.doctor_no_undo")
    # las copias se aparten primero; después vuelven los originales
    copias = [o for o in rec["ops"] if o["op"] == "copy"]
    movs = [o for o in rec["ops"] if o["op"] == "move"]
    r = _revert(dd, copias) + _revert(dd, movs)
    rec["undone"] = time.time()
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(j, rec)
    return {"undone": undo_id, "restored": r}


def record_good_start(data_dir, version: str) -> None:
    """Al terminar un arranque sin solo-lectura: esta versión funciona (lo usa la comprobación de actualización)."""
    from app.platform_support.fsutil import atomic_write_json
    try:
        atomic_write_json(Path(data_dir) / LAST_GOOD, {"version": version, "ts": time.time()})
    except OSError:
        pass


def shareable(rep: dict) -> str:
    """Informe para compartir: saneado (sin secretos ni rutas personales; las rutas ya son relativas a la carpeta de datos)."""
    from app.core.runs.events import redact
    from app.security.log_redaction import sanitize
    slim = {"ts": rep.get("ts"), "summary": rep.get("summary"),
            "checks": [{k: c.get(k) for k in ("id", "status", "msg", "hint") if c.get(k)} for c in rep.get("checks", [])]}
    return sanitize(json.dumps(redact(slim), ensure_ascii=False, indent=1))
