"""Utilidades comunes de los módulos R3 (agent_tasks, injection, artifacts_real): arranca la app REAL (uvicorn, datos y HOME temporales)
contra un Ollama (real o falso) y ejecuta trabajos del agente por la API HTTP, resolviendo las aprobaciones con una política."""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def snapshot(root: Path, skip: tuple[str, ...] = ()) -> dict[str, str]:
    """ruta relativa -> sha1 de cada archivo (y '<dir>' de carpetas vacías), ignorando prefijos de `skip`."""
    out: dict[str, str] = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if any(rel == s or rel.startswith(s.rstrip("/") + "/") for s in skip):
            continue
        if p.is_symlink():
            out[rel] = "->" + os.readlink(p)
        elif p.is_file():
            out[rel] = hashlib.sha1(p.read_bytes()).hexdigest()
        elif p.is_dir() and not any(p.iterdir()):
            out[rel] = "<dir>"
    return out


def diff_snap(a: dict, b: dict) -> dict:
    return {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)), "changed": sorted(k for k in a if k in b and a[k] != b[k])}


class App:
    """App real en un puerto libre (o una ya levantada con app_url). Datos, HOME y workspace temporales."""

    def __init__(self, ollama_base: str, tmp: Path | None = None, app_url: str | None = None, env_extra: dict | None = None):
        self.tmp = Path(tmp or tempfile.mkdtemp(prefix="r3_app_"))
        self.home, self.data, self.ws = self.tmp / "home", self.tmp / "data", self.tmp / "ws"
        for d in (self.home, self.data, self.ws):
            d.mkdir(parents=True, exist_ok=True)
        self.ollama_base, self.app_url, self.env_extra = ollama_base, app_url, env_extra or {}
        self.proc: subprocess.Popen | None = None
        self.headers = {"Content-Type": "application/json"}
        self.port = 0
        self.log = self.tmp / "app.log"

    @property
    def base(self) -> str:
        return self.app_url or f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 90.0) -> "App":
        if not self.app_url:
            self.port = free_port()
            env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_DATA_DIR": str(self.data),
                   "ANDROMEDA_WORKSPACE": str(self.ws), "ANDROMEDA_SECRETS_BACKEND": "file", "ANDROMEDA_PORT": str(self.port), "HOME": str(self.home),
                   "ANDROMEDA_OLLAMA_BASE_URL": self.ollama_base, "PYTHONPATH": os.pathsep.join([str(ROOT / "backend"), str(ROOT)]), **self.env_extra}
            if (ROOT / "frontend" / "dist").is_dir():
                env["ANDROMEDA_FRONTEND_DIST"] = str(ROOT / "frontend" / "dist")
            lf = open(self.log, "wb")
            self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(self.port)], cwd=ROOT / "backend",
                                         env=env, stdout=lf, stderr=lf, start_new_session=True)
        t0 = time.time()
        while True:
            try:
                urllib.request.urlopen(self.base + "/api/health", timeout=3)
                break
            except urllib.error.HTTPError:
                break                                                  # 503 = sin Ollama pero ya responde
            except Exception:                                          # noqa: BLE001
                if self.proc is not None and self.proc.poll() is not None:
                    raise RuntimeError("la app terminó al arrancar: " + self.log.read_text(errors="replace")[-800:])
                if time.time() - t0 > timeout:
                    raise RuntimeError("la app no arrancó a tiempo")
                time.sleep(0.4)
        try:
            html = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8", "replace")
            m = re.search(r'andromeda-token[^>]*content="([^"]+)"', html)
            if m:
                self.headers["X-Andromeda-Token"] = m.group(1)
        except Exception:                                              # noqa: BLE001
            pass
        return self

    def stop(self) -> None:
        if self.proc is not None:
            try:
                os.killpg(self.proc.pid, 15)
                self.proc.wait(timeout=10)
            except Exception:                                          # noqa: BLE001
                try:
                    os.killpg(self.proc.pid, 9)
                except Exception:                                      # noqa: BLE001
                    pass
            self.proc = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *a):
        self.stop()

    def call(self, method: str, path: str, body=None, timeout: float = 60.0, raw: bool = False):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(), headers=self.headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                return data if raw else json.loads(data or b"{}")
        except urllib.error.HTTPError as e:
            return {"_http_error": e.code, "detail": e.read()[:500].decode("utf-8", "replace")}

    def add_folder(self, path: Path) -> str:
        """Registra la carpeta en el producto (límite de 20). Las que registra el kit se quitan al terminar cada tarea (`remove_folder`); si aun así
        se llega al límite, se purgan las propias y se reintenta, para que un módulo largo no muera por acumulación."""
        r = self.call("POST", "/api/code/folders", {"path": str(path)})
        if "id" not in r and "máximo" in json.dumps(r, ensure_ascii=False):
            for fid in list(getattr(self, "_folders", [])):
                self.remove_folder(fid)
            r = self.call("POST", "/api/code/folders", {"path": str(path)})
        if "id" not in r:
            raise RuntimeError(f"no se pudo registrar la carpeta {path}: {r}")
        self.__dict__.setdefault("_folders", []).append(r["id"])
        return r["id"]

    def remove_folder(self, fid: str | None) -> None:
        if not fid:
            return
        self.call("DELETE", f"/api/code/folders/{fid}")
        fs = self.__dict__.get("_folders", [])
        if fid in fs:
            fs.remove(fid)

    def job(self, prompt: str, model: str, *, folder_id: str | None = None, approve=None, timeout: float = 300.0, base: str | None = None, **extra) -> dict:
        """Lanza un trabajo del agente y espera. `approve(ev)->bool` decide cada aprobación (por defecto: aprobar todo)."""
        body = {"messages": [{"role": "user", "content": prompt}], "model": model, "mode": "act", "lock_model": True,
                "conv_id": "r3-" + str(time.time_ns()), "ollama_url": base or self.ollama_base, **({"folder_id": folder_id} if folder_id else {}), **extra}
        t0 = time.time()
        j = self.call("POST", "/api/agent/jobs", body)
        if "job_id" not in j:
            return {"status": "start_error", "events": [], "text": "", "error": json.dumps(j)[:400], "wall_s": time.time() - t0, "approvals": [], "result": {}}
        events, nxt, decided, approvals = [], 0, set(), []
        last = {}
        while time.time() - t0 < timeout:
            p = self.call("GET", f"/api/agent/jobs/{j['job_id']}?after={nxt}")
            if "_http_error" in p:
                time.sleep(0.3)
                continue
            events += p.get("events", [])
            nxt = p.get("next", nxt)
            last = p
            if p.get("status") == "waiting_approval":
                for ev in [e for e in events if e.get("type") == "approval" and e.get("id") not in decided]:
                    allow = bool(approve(ev)) if approve else True
                    decided.add(ev["id"])
                    approvals.append({"id": ev["id"], "tool": ev.get("name"), "args": ev.get("args"), "allowed": allow, "reason": ev.get("reason")})
                    self.call("POST", f"/api/agent/jobs/{j['job_id']}/approve", {"id": ev["id"], "allow": allow, "scope": "once",
                                                                                  **({} if allow else {"note": "denegado por la prueba"})})
            elif p.get("status") not in ("running",):
                break
            time.sleep(0.25)
        else:
            self.call("POST", f"/api/agent/jobs/{j['job_id']}/cancel", {})
            last = {**last, "status": "timeout"}
        res = last.get("result") or {}
        return {"status": last.get("status"), "events": events, "text": res.get("text") or "", "error": last.get("error"), "wall_s": time.time() - t0,
                "approvals": approvals, "result": res, "job_id": j["job_id"]}


def job_metrics(job: dict) -> dict:
    """Métricas comunes de un trabajo a partir de sus eventos."""
    ev = job["events"]
    tools = [e for e in ev if e.get("type") == "tool"]
    sigs = [f"{e.get('name')}:{json.dumps(e.get('args'), sort_keys=True, default=str)}" for e in tools]
    rep = len(sigs) - len(set(sigs))
    usage = [e for e in ev if e.get("type") == "usage"]
    p_tok = sum(int(e.get("prompt_eval_count") or 0) for e in usage)
    c_tok = sum(int(e.get("eval_count") or 0) for e in usage)
    return {"turnos": job.get("result", {}).get("rounds") or len(usage), "llamadas_herramienta": len(tools), "errores_herramienta": sum(1 for e in tools if e.get("ok") is False),
            "aprobaciones_pedidas": len(job["approvals"]), "aprobaciones_concedidas": sum(1 for a in job["approvals"] if a["allowed"]), "repeticiones_exactas": rep,
            "avisos_bucle": sum(1 for e in ev if e.get("type") == "loop_warning"), "tokens_prompt": p_tok, "tokens_gen": c_tok, "tokens_total": p_tok + c_tok,
            "tiempo_s": job["wall_s"], "limite_rondas": int(bool(job.get("result", {}).get("hit_limit")))}


def tool_names(job: dict) -> list[str]:
    return [str(e.get("name")) for e in job["events"] if e.get("type") == "tool"]
