"""observatory.py — monitor de Andromeda Lite desde FUERA y extracción de hallazgos con evidencia.

Principios:
· Solo lectura: sondea la API HTTP de Lite, lee `/api/ps` de Ollama y analiza (si se configuran) el registro de accesos y una carpeta de código. No instala nada en Lite.
· Cada hallazgo guarda su evidencia y su N. Lo no observable se declara «sin datos», nunca se rellena.
· Las rutas de Lite proceden de la documentación del proyecto y NO están verificadas contra una instancia real: si una ruta no existe se registra como 404, no como fallo.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, urlsplit

from . import net_guard, stats
from .store import Store
from app.ollama_resolver import OLLAMA_PORT, ollama_url

from .targets.ollama import Ollama, OllamaError

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
DEFAULTS = {"lite_url": "", "ollama_url": "", "lite_log_path": "", "lite_src_dir": "", "interval_s": 5}
CANDIDATE_PORTS = [8771, 8772, 8773, 8774, 8775, 8000, 8080, 8765, 8731, 7860, 5000, 3000, 8888, 9000]   # 8771-8775: Andromeda Lite desktop's own port list
AUTODETECT_INTERVAL_S = 10.0
PROBE_ROUTES = ["/api/health", "/api/health/instance", "/api/status", "/api/models/active", "/api/models/ollama", "/api/uistate", "/api/schedules", "/api/metrics/agent/runs", "/api/metrics/agent/tools"]
HEAVY_ROUTES = ["/api/voice/model", "/api/alerts", "/api/security/overview", "/api/health/hardware"]       # los que la auditoría vinculó al bloqueo al abrir Ajustes
LITERAL_RX = re.compile(r"""["'](?:mistral|llama3(?:\.\d)?|gemma2?|qwen2?(?:\.5)?(?:-coder)?|phi3?)[\w.-]*:\d+(?:\.\d+)?b[\w-]*["']""", re.I)
INTERVAL_RX = re.compile(r"setInterval\s*\([^;]*?,\s*(\d{3,6})\s*\)|refetchInterval\s*:\s*(\d{3,6})|pollInterval\s*[:=]\s*(\d{3,6})")
SRC_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".json", ".yaml", ".yml", ".toml", ".html"}
SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__", ".venv", "venv"}


def _hp(url: str) -> tuple[str, int]:
    u = urlparse(url if "//" in url else "http://" + url)
    return u.hostname or "127.0.0.1", u.port or 80


BENCH_ACTIVE = lambda: False                     # noqa: E731 — lo sustituye __init__: True mientras corre una prueba de modelos


def _lite_num_ctx() -> int | None:
    try:
        from app.providers.inference_tuning import current_hardware, options_from_hardware
        return int(options_from_hardware({}, current_hardware()).get("num_ctx") or 0) or None
    except Exception:  # noqa: BLE001
        return None


EXTRA_GET_HEADERS: dict = {}        # set by an embedding host (Lite's «Diagnóstico avanzado») so read-only probes pass its read gate


def http_get(url: str, path: str, timeout: float = 3.0, max_bytes: int = 65536) -> tuple[int | None, float | None, bytes]:
    """(estado, ms, cuerpo). Estado None = sin conexión. El tiempo es del reloj monotónico de Dev."""
    host, port = _hp(url)
    t0 = time.perf_counter_ns()
    c = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        c.request("GET", path, headers={"User-Agent": "AndromedaDev-observatory/1", **EXTRA_GET_HEADERS})
        r = c.getresponse()
        body = r.read(max_bytes)
        return r.status, (time.perf_counter_ns() - t0) / 1e6, body
    except (OSError, http.client.HTTPException):
        return None, None, b""
    finally:
        c.close()


# ── análisis de registros ───────────────────────────────────────────────────────────────────────────────────
_RX_UVI = re.compile(r'"(?P<m>GET|POST|PUT|PATCH|DELETE) (?P<p>\S+) HTTP/[\d.]+"\s+(?P<s>\d{3})')
_RX_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")


def _status(v: object) -> int:
    try:
        n = int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return n if 100 <= n <= 599 else 0


def parse_log(text: str) -> list[dict]:
    """Eventos {ts|None, m, p, s, ms|None, raw_kind}. Admite uvicorn (con o sin marca), líneas JSON y mensajes de httpx. Lo que no entiende lo ignora."""
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        ts = None
        m = _RX_TS.match(ln)
        if m:
            try:
                ts = time.mktime(time.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                ts = None
        if ln.startswith("{"):
            try:
                d = json.loads(ln)
                p = d.get("path") or d.get("url")
                if isinstance(p, str) and p:
                    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None      # noqa: E731
                    meth = d.get("method")
                    out.append({"ts": num(d.get("ts") if d.get("ts") is not None else d.get("time")) or ts,
                                "m": (meth if isinstance(meth, str) and meth.isalpha() and len(meth) <= 10 else "GET").upper(),
                                "p": urlsplit(p).path[:200] or "/", "s": _status(d.get("status")), "ms": num(d.get("ms") if d.get("ms") is not None else d.get("duration_ms"))})
                    continue
            except (json.JSONDecodeError, ValueError):
                pass
        mm = _RX_UVI.search(ln)
        if mm:
            out.append({"ts": ts, "m": mm.group("m"), "p": mm.group("p").split("?")[0], "s": int(mm.group("s")), "ms": None})
        elif "api.github.com" in ln or "releases/latest" in ln:
            out.append({"ts": ts, "m": "GET", "p": "github:update-check", "s": 200, "ms": None, "ext": True})
        elif "Started server process" in ln or "Uvicorn running" in ln or "Application startup" in ln:
            out.append({"ts": ts, "m": "EVENT", "p": "server-start", "s": 0, "ms": None})
    return out


LOG_EXT = {".log", ".txt", ".jsonl"}


def confine_log_path(path: object) -> str:
    """A log must be a regular, non-symlink file with a log-like extension. Returns its realpath."""
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("ruta de registro no válida")
    if os.path.islink(path):
        raise ValueError("el registro no puede ser un enlace simbólico")
    real = os.path.realpath(path)
    if not os.path.isfile(real) or Path(real).suffix.lower() not in LOG_EXT:
        raise ValueError("el registro debe ser un archivo normal .log, .txt o .jsonl")
    return real


def confine_src_dir(path: object) -> str:
    """The source folder must be a real directory (not a symlink). Returns its realpath."""
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("carpeta de código no válida")
    if os.path.islink(path):
        raise ValueError("la carpeta no puede ser un enlace simbólico")
    real = os.path.realpath(path)
    if not os.path.isdir(real):
        raise ValueError("la carpeta de código no existe")
    return real


def read_tail(path: str, max_bytes: int = 4_000_000) -> str:
    p = Path(confine_log_path(path))
    with p.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - max_bytes))
        return f.read().decode("utf-8", "replace")


def scan_source(root: str, limit: int = 40) -> dict:
    """Escaneo estático: literales de modelo y periodos de sondeo. Solo lee archivos de texto, ignora dependencias y compilados."""
    lits, ivs, files = [], [], 0
    base = Path(root)
    for f in base.rglob("*"):
        if f.is_symlink() or not f.is_file() or f.suffix.lower() not in SRC_EXT or any(part in SKIP_DIRS for part in f.relative_to(base).parts):
            continue
        try:
            if f.stat().st_size > 1_500_000:
                continue
            txt = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        files += 1
        rel = str(f.relative_to(base))
        for i, ln in enumerate(txt.splitlines(), 1):
            if LITERAL_RX.search(ln):
                lits.append({"file": rel, "line": i, "text": ln.strip()[:160]})
            m = INTERVAL_RX.search(ln)
            if m:
                ms = int(next(g for g in m.groups() if g))
                ivs.append({"file": rel, "line": i, "ms": ms, "text": ln.strip()[:160]})
    return {"files": files, "literals": lits[:limit], "intervals": sorted(ivs, key=lambda x: x["ms"])[:limit]}


# ── plantillas de propuesta ─────────────────────────────────────────────────────────────────────────────────
def _prompt(titulo: str, evidencia: list[str], tarea: str, criterio: str, no_tocar: str = "El CSS congelado del producto ni dependencias nuevas sin aprobación.") -> str:
    ev = "\n".join(f"- {e}" for e in evidencia)
    return (f"Contexto: Andromeda Developer (herramienta de revisión) ha observado un problema en Andromeda Lite desde fuera, con evidencia medida.\n\n"
            f"Hallazgo: {titulo}\n\nEvidencia:\n{ev}\n\nTarea: {tarea}\n\nCriterio de aceptación (medible): {criterio}\n\nNo tocar: {no_tocar}\n\n"
            f"Antes de cambiar nada, reproduce la medición, propón el cambio mínimo y dime cómo volver a medir para confirmar la mejora.")


def _json_dict(body: bytes) -> dict | None:
    try:
        d = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _is_lite(url: str, health_status: int | None, health_body: bytes) -> bool:
    """Andromeda Lite has no /api/version (that is Ollama's). It identifies itself with /api/health/instance ({instance, version}) and with a
    /api/health body that carries status + hardware_tier + ollama, which is also served (503) while it boots. A bare {"status": "ok"} is not enough."""
    st, _ms, body = http_get(url, "/api/health/instance", 0.8)
    d = _json_dict(body) if st == 200 else None
    if d is not None and "instance" in d and "version" in d:
        return True
    h = _json_dict(health_body) if health_status in (200, 503) else None
    return h is not None and "status" in h and "hardware_tier" in h and "ollama" in h


class Observatory:
    def __init__(self, store: Store):
        self.store = store
        self._lock = threading.RLock()
        self._thr: threading.Thread | None = None
        self._stop = threading.Event()
        self._probe_cancel = threading.Event()               # set by cancel_probes(); sweep and blocking_test check it between requests
        self.last: dict = {}
        self.active_probe: dict = {}
        self.last_error: str | None = None

    # ── configuración ──
    def config(self) -> dict:
        c = {**DEFAULTS, **(self.store.get_setting("observatory", {}) or {})}
        return c

    def set_config(self, d: dict) -> dict:
        c = self.config()
        for k in DEFAULTS:
            if k in d:
                c[k] = d[k]
        try:
            if c["lite_url"]:                                           # empty means "not configured"
                c["lite_url"] = net_guard.parse_loopback_http_url(c["lite_url"], 80)
            if c["ollama_url"]:
                c["ollama_url"] = net_guard.parse_loopback_http_url(c["ollama_url"] or ollama_url(), OLLAMA_PORT)
        except ValueError as e:
            raise ValueError(f"Dev solo observa servicios de esta misma máquina (127.0.0.1): {e}") from e
        c["interval_s"] = max(2, min(60, int(c["interval_s"] or 5)))
        for k in ("lite_log_path", "lite_src_dir"):
            c[k] = (c[k] or "").strip() if isinstance(c[k], str) or c[k] is None else c[k]
        if c["lite_log_path"]:
            c["lite_log_path"] = confine_log_path(c["lite_log_path"])
        if c["lite_src_dir"]:
            c["lite_src_dir"] = confine_src_dir(c["lite_src_dir"])
        self.store.set_setting("observatory", c)
        return c

    # ── descubrimiento y sondeo ──
    def discover(self) -> list[dict]:
        found = []
        for port in CANDIDATE_PORTS:
            url = f"http://127.0.0.1:{port}"
            st, ms, body = http_get(url, "/api/health", 0.6)
            if st is None:
                continue
            ver = http_get(url, "/api/version", 0.8)
            looks = st in (200, 503) and (b"status" in body or b"ok" in body or ver[0] == 200)
            strong = _is_lite(url, st, body)
            found.append({"url": url, "health_status": st, "version_status": ver[0], "parece_lite": looks,
                          "strong": strong,                               # Lite's own identity (see _is_lite): the only shape that auto-connects
                          "nota": "Coincide con la forma de Lite (/api/health y /api/version), pero no está verificado que sea Andromeda." if looks else "Responde, pero no parece Lite."})
        return found

    # ── automatic connection ──
    def autodetect(self) -> dict:
        """Connect to a local Lite without being told where it is. Only 127.0.0.1 candidates; with exactly one that answers like Lite it is saved and the
        monitor starts; with none or several nothing is chosen. A URL the person saved is never replaced."""
        if self.config()["lite_url"]:
            return {"connected": False, "skipped": "configured", "candidates": []}
        cands = [c for c in self.discover() if c.get("strong")]
        if len(cands) != 1:
            return {"connected": False, "candidates": cands}
        url = cands[0]["url"]
        self.set_config({"lite_url": url})
        self.store.set_setting("observatory_auto", {"url": url, "ts": time.time()})
        self.start()
        return {"connected": True, "url": url, "candidates": cands}

    def auto_info(self) -> dict | None:
        a = self.store.get_setting("observatory_auto", None)
        return a if a and a.get("url") == self.config()["lite_url"] else None       # stale once the person changes the URL

    def start_autodetect(self) -> None:
        with self._lock:
            if getattr(self, "_auto_thr", None) and self._auto_thr.is_alive():
                return
            self._auto_stop = threading.Event()
            stop = self._auto_stop

            def loop():
                while not stop.is_set():
                    try:
                        if self.config()["lite_url"] or self.autodetect()["connected"]:
                            return
                    except Exception:  # noqa: BLE001 — discovery must never kill the app
                        pass
                    stop.wait(AUTODETECT_INTERVAL_S)
            self._auto_thr = threading.Thread(target=loop, daemon=True, name="adev-autodetect")
            self._auto_thr.start()

    def stop_autodetect(self) -> None:
        if getattr(self, "_auto_stop", None):
            self._auto_stop.set()

    def snapshot(self) -> dict:
        c = self.config()
        snap: dict = {"ts": time.time(), "config": c, "lite": {"configured": bool(c["lite_url"])}, "ollama": {}}
        if c["lite_url"]:
            st, ms, body = http_get(c["lite_url"], "/api/health", 2.5)
            ver = None
            for vp in ("/api/health/instance", "/api/version"):             # Lite reports its version on /api/health/instance
                v = http_get(c["lite_url"], vp, 2.5)
                if v[0] == 200:
                    try:
                        ver = json.loads(v[2]).get("version")
                    except (json.JSONDecodeError, AttributeError):
                        ver = None
                    if ver:
                        break
            snap["lite"].update({"reachable": st is not None, "health_status": st, "health_ms": ms, "version": ver})
        ol = Ollama(c["ollama_url"])
        try:
            ps = ol.ps()
            snap["ollama"] = {"reachable": True, "version": ol.version(), "loaded": [{"name": m.get("name"), "size_vram": m.get("size_vram"), "size": m.get("size"),
                                                                                       "context_length": m.get("context_length"), "expires_at": m.get("expires_at")} for m in ps]}
        except OllamaError as e:
            snap["ollama"] = {"reachable": False, "error": str(e)[:120]}
        return snap

    # ── muestreo continuo ──
    def sample_once(self) -> dict:
        snap = self.snapshot()
        now = snap["ts"]
        rows = []
        lt = snap["lite"]
        if lt.get("configured"):
            rows.append((now, "lite", "up", 1.0 if lt.get("reachable") else 0.0, None))
            if lt.get("health_ms") is not None:
                rows.append((now, "lite", "health_ms", lt["health_ms"], json.dumps({"status": lt.get("health_status")})))
        ol = snap["ollama"]
        if ol.get("reachable"):
            rows.append((now, "ollama", "loaded_n", float(len(ol["loaded"])), json.dumps({"names": [m["name"] for m in ol["loaded"]], "ctx": [m.get("context_length") for m in ol["loaded"]],
                                                                                     "bench": bool(BENCH_ACTIVE())})))
        else:
            rows.append((now, "ollama", "up", 0.0, None))
        with self.store.tx() as cx:
            cx.executemany("INSERT INTO observations(ts,source,key,value,meta) VALUES(?,?,?,?,?)", rows)
            if int(now) % 600 < self.config()["interval_s"]:        # retención: 3 días
                cx.execute("DELETE FROM observations WHERE ts<?", (now - 3 * 86400,))
        self.last = snap
        return snap

    def start(self) -> None:
        with self._lock:
            if self._thr and self._thr.is_alive():
                return
            self._stop.clear()
            self._thr = threading.Thread(target=self._loop, name="observatory", daemon=True)
            self._thr.start()

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thr and self._thr.is_alive() and not self._stop.is_set())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_once()
            except Exception as e:  # noqa: BLE001 — un error de muestreo no debe matar el monitor, pero se ve
                self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
            self._stop.wait(self.config()["interval_s"])

    def series(self, source: str, key: str, since_s: int = 900) -> list[dict]:
        return self.store.q("SELECT ts,value,meta FROM observations WHERE source=? AND key=? AND ts>? ORDER BY ts", (source, key, time.time() - since_s))

    # ── sondeos activos (a petición) ──
    def cancel_probes(self) -> None:
        """Ask a running sweep or blocking test to stop at its next request."""
        self._probe_cancel.set()

    def sweep(self, reps: int = 10) -> dict:
        c = self.config()
        if not c["lite_url"]:
            raise ValueError("configura la URL de Lite primero")
        self._probe_cancel.clear()
        out = []
        for r in PROBE_ROUTES + HEAVY_ROUTES:
            ts, codes = [], {}
            for _ in range(reps):
                if self._probe_cancel.is_set():
                    break
                st, ms, _b = http_get(c["lite_url"], r, 6.0)
                codes[str(st)] = codes.get(str(st), 0) + 1
                if st == 200 and ms is not None:
                    ts.append(ms)
                time.sleep(0.02)
            s = stats.summarize(ts, ci=False) if ts else None
            out.append({"route": r, "heavy": r in HEAVY_ROUTES, "codes": codes, "n_ok": len(ts), "p50": s["p50"] if s else None, "p95": s["p95"] if s and len(ts) >= 20 else None, "max": max(ts) if ts else None})
        self.active_probe["sweep"] = {"ts": time.time(), "reps": reps, "rows": out}
        return self.active_probe["sweep"]

    def blocking_test(self, seconds: float = 8.0) -> dict:
        """¿Un endpoint pesado bloquea a los demás? Mide /api/health solo y mientras se castiga a los pesados desde otro hilo."""
        c = self.config()
        if not c["lite_url"]:
            raise ValueError("configura la URL de Lite primero")

        self._probe_cancel.clear()

        def phase(load: bool) -> list[float]:
            stop = threading.Event()
            th = None
            if load:
                def hammer():
                    i = 0
                    while not stop.is_set() and not self._probe_cancel.is_set():
                        http_get(c["lite_url"], HEAVY_ROUTES[i % len(HEAVY_ROUTES)], 8.0)
                        i += 1
                th = threading.Thread(target=hammer, daemon=True, name="adev-hammer"); th.start()
            ts = []
            end = time.time() + seconds / 2
            try:
                while time.time() < end and not self._probe_cancel.is_set():
                    st, ms, _b = http_get(c["lite_url"], "/api/health", 8.0)
                    if st == 200 and ms is not None:
                        ts.append(ms)
                    time.sleep(0.05)
            finally:
                stop.set()
                if th is not None:
                    th.join(10.0)                            # the hammer never outlives the call (each request is bounded by its 8 s timeout)
            return ts
        base = phase(False)
        under = phase(True)
        sb = stats.summarize(base, ci=False) if base else None
        su = stats.summarize(under, ci=False) if under else None
        res = {"ts": time.time(), "n_base": len(base), "n_load": len(under), "base_p50": sb["p50"] if sb else None, "load_p50": su["p50"] if su else None,
               "base_p95": sb["p95"] if sb and len(base) >= 20 else None, "load_p95": su["p95"] if su and len(under) >= 20 else None,
               "load_max": max(under) if under else None, "base_max": max(base) if base else None, "heavy": HEAVY_ROUTES}
        self.active_probe["blocking"] = res
        return res

    # ── análisis: reglas → hallazgos ──
    def analyze(self) -> dict:
        c = self.config()
        found: list[dict] = []
        events: list[dict] = []
        log_info = {"configured": bool(c["lite_log_path"]), "events": 0}
        if c["lite_log_path"]:
            try:
                events = parse_log(read_tail(c["lite_log_path"]))
                log_info.update({"events": len(events), "with_ts": sum(1 for e in events if e["ts"])})
            except OSError as e:
                log_info["error"] = f"{type(e).__name__}: {e}"
        src = None
        if c["lite_src_dir"]:
            try:
                src = scan_source(c["lite_src_dir"])
            except OSError as e:
                log_info["src_error"] = str(e)
        found += self._r_startup_503(events, c)
        found += self._r_polling(events)
        found += self._r_boot_update(events)
        found += self._r_blocking()
        found += self._r_latency()
        found += self._r_numctx()
        found += self._r_downtime()
        if src is not None:
            found += self._r_literals(src)
            found += self._r_intervals(src)
        ids = self._upsert(found)
        return {"ts": time.time(), "log": log_info, "source": {"files": src["files"]} if src else None, "rules_fired": len(found), "ids": ids,
                "not_evaluated": self._not_evaluated(c, events, src)}

    def _not_evaluated(self, c, events, src) -> list[str]:
        out = []
        if not c["lite_url"]:
            out.append("Sin URL de Lite: no se evalúan latencia, bloqueo ni arranque por sondeo.")
        if not c["lite_log_path"]:
            out.append("Sin registro de accesos: no se evalúan sondeo excesivo, 503 de arranque ni comprobación de actualizaciones.")
        elif events and not any(e["ts"] for e in events):
            out.append("El registro no tiene marcas de tiempo: se reparte por rutas pero no se calculan peticiones por minuto.")
        if not c["lite_src_dir"]:
            out.append("Sin carpeta de código: no se evalúan literales de modelo ni periodos de sondeo estáticos.")
        if "blocking" not in self.active_probe:
            out.append("Prueba de bloqueo no ejecutada.")
        if "sweep" not in self.active_probe:
            out.append("Barrido de rutas no ejecutado.")
        return out

    def _upsert(self, found: list[dict]) -> list[str]:
        now = time.time()
        ids = []
        with self.store.tx() as c:
            for f in found:
                fid = f"LF-{f['rule']}"
                row = c.execute("SELECT state,seen_count FROM findings WHERE id=?", (fid,)).fetchone()
                ev = json.dumps(f["evidence"], ensure_ascii=False)
                prop = json.dumps({"titulo": f["proposal_title"], "prompt": f["prompt"]}, ensure_ascii=False)
                if row is None:
                    c.execute("INSERT INTO findings(id,title,state,severity,source,detail,created_utc,rule,evidence,n,proposal,updated_utc,seen_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)",
                              (fid, f["title"], "NUEVO", f["severity"], "lite-observatory", f["detail"], now, f["rule"], ev, f["n"], prop, now))
                else:
                    state = "REABIERTO" if row["state"] == "RESUELTO" else row["state"]
                    c.execute("UPDATE findings SET title=?, severity=?, detail=?, evidence=?, n=?, proposal=?, updated_utc=?, seen_count=seen_count+1, state=? WHERE id=?",
                              (f["title"], f["severity"], f["detail"], ev, f["n"], prop, now, state, fid))
                ids.append(fid)
        return ids

    # reglas ----------------------------------------------------------------------------------------------
    def _r_startup_503(self, events, c):
        by_ts = [e for e in events if e["p"] in ("/api/models/ollama", "/api/health", "/api/status", "/api/models/active") and e["s"] == 503]
        if not by_ts:
            return []
        paths = sorted({e["p"] for e in by_ts})
        starts = [e for e in events if e["p"] == "server-start"]
        ev = {"respuestas_503": len(by_ts), "rutas": paths, "ejemplos": [{"ruta": e["p"], "ts": e["ts"]} for e in by_ts[:5]], "arranques_en_registro": len(starts)}
        return [dict(rule="STARTUP-503", title="Lite responde 503 al arrancar mientras Ollama aún no está listo", severity="media", n=len(by_ts), evidence=ev,
                     detail=f"{len(by_ts)} respuestas 503 en el registro, en {', '.join(paths)}. Un 503 al arrancar es una carrera de inicio, no un fallo permanente.",
                     proposal_title="Esperar a Ollama con reintentos acotados en vez de devolver 503",
                     prompt=_prompt("503 de arranque por carrera con Ollama", [f"{len(by_ts)} respuestas 503 en {', '.join(paths)}"] + [f"{e['p']} @ {time.strftime('%H:%M:%S', time.localtime(e['ts'])) if e['ts'] else 's/ts'}" for e in by_ts[:3]],
                                    "Hacer que el arranque espere (con reintentos con backoff y tope) a que Ollama esté listo y que las rutas de modelos devuelvan un estado «iniciando» explícito en vez de 503 sin más.",
                                    "En 10 arranques en frío consecutivos, 0 respuestas 503 a /api/models/ollama tras /api/health 200 (medible con Andromeda Dev, campaña de arranque)."))]

    def _r_polling(self, events):
        ts_ev = [e for e in events if e["ts"] and e["m"] == "GET" and not e.get("ext")]
        if len(ts_ev) < 30:
            return []
        span = (max(e["ts"] for e in ts_ev) - min(e["ts"] for e in ts_ev)) or 1
        by: dict[str, int] = {}
        for e in ts_ev:
            by[e["p"]] = by.get(e["p"], 0) + 1
        rows = sorted(({"ruta": p, "n": n, "por_min": round(n / span * 60, 1)} for p, n in by.items()), key=lambda r: -r["por_min"])
        hot = [r for r in rows if r["por_min"] >= 20 and r["n"] >= 30]
        if not hot:
            return []
        total_min = len(ts_ev) / span * 60
        ev = {"ventana_s": round(span), "peticiones": len(ts_ev), "por_min_total": round(total_min, 1), "rutas_calientes": hot[:6]}
        return [dict(rule="POLLING", title="Sondeo excesivo: rutas consultadas más de 20 veces por minuto", severity="media", n=len(ts_ev), evidence=ev,
                     detail=f"{len(ts_ev)} peticiones GET en {round(span)} s ({round(total_min)} por minuto). Más llamadas: " + ", ".join(f"{r['ruta']} ({r['por_min']}/min)" for r in hot[:3]) + ".",
                     proposal_title="Sustituir el sondeo por eventos (SSE) o ampliar el intervalo con retroceso",
                     prompt=_prompt("Sondeo excesivo de rutas de estado", [f"{r['ruta']}: {r['n']} peticiones, {r['por_min']}/min" for r in hot[:4]] + [f"Ventana: {round(span)} s, {len(ts_ev)} peticiones"],
                                    "Reducir el sondeo: usar el canal de eventos existente o un intervalo con retroceso exponencial cuando no hay cambios, y pausarlo con la ventana en segundo plano.",
                                    f"Con la app inactiva, menos de 6 peticiones por minuto en total (ahora {round(total_min)}), medido sobre una ventana ≥ 5 min."))]

    def _r_boot_update(self, events):
        ext = [e for e in events if e.get("ext")]
        starts = [e for e in events if e["p"] == "server-start" and e["ts"]]
        if not ext:
            return []
        near = [e for e in ext if e["ts"] and any(0 <= e["ts"] - s["ts"] <= 60 for s in starts)] if starts else []
        sel = near or ext
        return [dict(rule="BOOT-UPDATE", title="Comprobación de actualizaciones contra GitHub durante el arranque", severity="baja", n=len(sel),
                     evidence={"llamadas": len(sel), "en_los_60s_tras_arrancar": len(near), "arranques_en_registro": len(starts)},
                     detail=f"{len(sel)} llamada(s) externas a GitHub" + (f", {len(near)} dentro de los 60 s posteriores al arranque." if near else "."),
                     proposal_title="Mover la comprobación de actualizaciones fuera del camino de arranque",
                     prompt=_prompt("Llamada de red a GitHub en el arranque", [f"{len(sel)} llamadas a api.github.com/releases en el registro"] + ([f"{len(near)} en los 60 s tras el arranque"] if near else []),
                                    "Diferir la comprobación (p. ej. 60 s después de estar listo, una vez al día) y que sea opcional/desactivable sin red.", "0 llamadas de red salientes antes de que /api/health sea 200 y 5 s después; arranque sin red igual de rápido que con red."))]

    def _r_blocking(self):
        b = self.active_probe.get("blocking")
        if not b or b["base_p50"] is None or b["load_p50"] is None:
            return []
        worse = b["load_p50"] / max(b["base_p50"], 0.05)
        if worse < 3 or b["load_p50"] < 150:
            return []
        return [dict(rule="BLOCKING", title="Endpoints pesados bloquean el resto de la API (bucle de eventos ocupado)", severity="alta", n=b["n_base"] + b["n_load"],
                     evidence={"p50_base_ms": round(b["base_p50"], 1), "p50_con_carga_ms": round(b["load_p50"], 1), "veces_peor": round(worse, 1), "max_con_carga_ms": round(b["load_max"] or 0, 1),
                               "n_base": b["n_base"], "n_con_carga": b["n_load"], "p95_base_ms": b["base_p95"], "p95_con_carga_ms": b["load_p95"], "rutas_pesadas": b["heavy"]},
                     detail=f"/api/health pasa de p50 {b['base_p50']:.0f} ms a {b['load_p50']:.0f} ms ({worse:.1f}×) mientras se consultan rutas de voz, alertas y seguridad.",
                     proposal_title="Sacar el trabajo bloqueante de los endpoints pesados del bucle de eventos",
                     prompt=_prompt("Bloqueo del bucle de eventos al consultar endpoints pesados", [f"/api/health p50 {b['base_p50']:.0f} ms sin carga → {b['load_p50']:.0f} ms con carga ({worse:.1f}×)", f"Máximo con carga: {(b['load_max'] or 0):.0f} ms", f"N: {b['n_base']} sin carga, {b['n_load']} con carga", "Rutas castigadas: " + ", ".join(b["heavy"])],
                                    "Identificar qué rutas pesadas ejecutan E/S o CPU síncrona dentro del bucle y moverlas a un hilo/proceso (run_in_executor / def síncrono) o cachearlas.",
                                    "Con la misma prueba de bloqueo de Andromeda Dev, p50 de /api/health con carga ≤ 2× el p50 sin carga y ≤ 100 ms."))]

    def _r_latency(self):
        sw = self.active_probe.get("sweep")
        if not sw:
            return []
        slow = [r for r in sw["rows"] if not r["heavy"] and r["p50"] is not None and r["p50"] > 300]
        if not slow:
            return []
        n = sum(r["n_ok"] for r in slow)
        return [dict(rule="LATENCY", title="Rutas de estado con p50 superior a 300 ms", severity="media", n=n,
                     evidence={"rutas": [{"ruta": r["route"], "p50_ms": round(r["p50"], 1), "max_ms": round(r["max"], 1), "n": r["n_ok"]} for r in slow], "reps_por_ruta": sw["reps"]},
                     detail="Lentas: " + ", ".join(f"{r['route']} ({r['p50']:.0f} ms)" for r in slow[:4]) + ". Con pocas repeticiones no se calcula p95.",
                     proposal_title="Revisar el coste de las rutas de estado lentas",
                     prompt=_prompt("Rutas de estado lentas", [f"{r['route']}: p50 {r['p50']:.0f} ms, máx {r['max']:.0f} ms, N={r['n_ok']}" for r in slow[:5]],
                                    "Perfilar esas rutas y mover a caché o a cálculo diferido lo que no deba calcularse por petición.", "p50 ≤ 100 ms para cada una en el mismo barrido (≥ 10 repeticiones)."))]

    def _r_numctx(self):
        rows = self.store.q("SELECT meta FROM observations WHERE source='ollama' AND key='loaded_n' AND ts>? ORDER BY ts DESC LIMIT 200", (time.time() - 3600,))
        ctxs = []
        for r in rows:
            try:
                m = json.loads(r["meta"] or "{}")
                if m.get("bench"):
                    continue                     # cargado por una prueba del diagnóstico, no por el chat de Lite
                for v in m.get("ctx", []):
                    if v:
                        ctxs.append(int(v))
            except (ValueError, TypeError):
                pass
        esperado = _lite_num_ctx()
        umbral = max(16384, esperado or 0)
        if not ctxs or max(ctxs) <= umbral:
            return []
        return [dict(rule="NUMCTX", title=f"Ventana de contexto mayor que la que fija Lite ({esperado or '?'})", severity="baja", n=len(ctxs),
                     evidence={"context_length_max": max(ctxs), "muestras": len(ctxs), "num_ctx_de_lite": esperado,
                               "nota": "Lite fija num_ctx en cada chat; un valor mayor indica que otro cliente de Ollama cargó el modelo o que una ruta de Lite no aplica sus opciones"},
                     detail=f"Ollama reporta context_length {max(ctxs)} en el modelo cargado. Una ventana grande reserva memoria de caché KV aunque el chat use poco contexto.",
                     proposal_title="Ajustar num_ctx a lo que el chat necesita y exponerlo por modelo",
                     prompt=_prompt("num_ctx alto por defecto", [f"context_length observado: {max(ctxs)} ({len(ctxs)} muestras de /api/ps)"],
                                    "Hacer num_ctx configurable por modelo con un valor por defecto acorde al hardware detectado.", "Con la misma conversación de prueba, memoria residente del modelo menor sin pérdida de calidad medida."))]

    def _r_downtime(self):
        rows = self.store.q("SELECT ts,value FROM observations WHERE source='lite' AND key='up' AND ts>? ORDER BY ts", (time.time() - 3600,))
        downs = [r for r in rows if r["value"] == 0.0]
        if len(rows) < 12 or len(downs) < 3:
            return []
        return [dict(rule="DOWNTIME", title="Lite dejó de responder durante la observación", severity="media", n=len(rows),
                     evidence={"muestras": len(rows), "sin_respuesta": len(downs), "primeras": [r["ts"] for r in downs[:3]]},
                     detail=f"{len(downs)} de {len(rows)} muestras de la última hora sin respuesta de /api/health.",
                     proposal_title="Investigar caídas o reinicios de Lite", prompt=_prompt("Lite sin respuesta", [f"{len(downs)}/{len(rows)} muestras sin respuesta en 1 h"], "Revisar el registro en esas marcas de tiempo y localizar el reinicio o bloqueo.", "0 muestras sin respuesta en una hora de observación en reposo."))]

    def _r_literals(self, src):
        lits = src["literals"]
        if not lits:
            return []
        return [dict(rule="LITERALS", title="Nombres de modelo escritos en el código", severity="baja", n=len(lits),
                     evidence={"ocurrencias": len(lits), "ejemplos": lits[:8], "archivos_escaneados": src["files"]},
                     detail=f"{len(lits)} literal(es) de modelo (p. ej. {lits[0]['text'][:60]}) en {lits[0]['file']}:{lits[0]['line']}.",
                     proposal_title="Sustituir los modelos fijos por el modelo activo configurado",
                     prompt=_prompt("Literales de modelo en el código", [f"{x['file']}:{x['line']} → {x['text'][:80]}" for x in lits[:6]], "Reemplazar cada literal por el modelo activo de ajustes (o una constante central) y fallar con mensaje claro si no hay ninguno.", "0 ocurrencias de literales de modelo fuera del archivo de valores por defecto (mismo escaneo de Andromeda Dev)."))]

    def _r_intervals(self, src):
        fast = [i for i in src["intervals"] if i["ms"] <= 5000]
        if not fast:
            return []
        return [dict(rule="INTERVALS", title="Periodos de sondeo de 5 s o menos en el código", severity="baja", n=len(fast),
                     evidence={"ocurrencias": len(fast), "ejemplos": fast[:8], "archivos_escaneados": src["files"]},
                     detail=f"{len(fast)} temporizador(es) ≤ 5 s; el más rápido {fast[0]['ms']} ms en {fast[0]['file']}:{fast[0]['line']}.",
                     proposal_title="Revisar los temporizadores más rápidos y pausarlos en segundo plano",
                     prompt=_prompt("Temporizadores de sondeo cortos", [f"{x['file']}:{x['line']} → cada {x['ms']} ms" for x in fast[:6]], "Revisar si cada uno es necesario; usar eventos o intervalos adaptativos y pausar con la ventana oculta.", "Ningún temporizador de sondeo ≤ 5 s sin condición de visibilidad (mismo escaneo)."))]

    # ── lectura para la UI ──
    def findings(self) -> list[dict]:
        rows = self.store.q("SELECT id,title,state,severity,detail,created_utc,updated_utc,rule,evidence,n,proposal,seen_count FROM findings WHERE source='lite-observatory' ORDER BY CASE severity WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END, updated_utc DESC")
        for r in rows:
            r["evidence"] = json.loads(r["evidence"]) if r["evidence"] else None
            r["proposal"] = json.loads(r["proposal"]) if r["proposal"] else None
        return rows

    def set_state(self, fid: str, state: str) -> None:
        if state not in ("NUEVO", "CONFIRMADO", "DESCARTADO", "RESUELTO"):
            raise ValueError("estado no válido")
        with self.store.tx() as c:
            n = c.execute("UPDATE findings SET state=?, updated_utc=? WHERE id=? AND source='lite-observatory'", (state, time.time(), fid)).rowcount
        if not n:
            raise KeyError(fid)
