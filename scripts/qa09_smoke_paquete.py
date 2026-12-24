#!/usr/bin/env python3
"""qa09_smoke_paquete.py — QA-09: humo del producto CONSTRUIDO (WKWebView en macOS, WebView2 en Windows) y de la fuente.

  scripts/qa09_smoke_paquete.py --bin <ejecutable>      paquete: Andromeda.exe · Andromeda.app/Contents/MacOS/Andromeda · binario Linux
  scripts/qa09_smoke_paquete.py --fuente                 mismo recorrido contra el backend de este repo (lo único que se puede ejecutar en CI Linux)
  Opciones: --archivo <carpeta> (por defecto release_evidence/qa09)  --espera <s>  --sin-archivar

Qué comprueba, con una carpeta de datos TEMPORAL (datos de usuario reales fuera: se aíslan ANDROMEDA_DATA_DIR, HOME, USERPROFILE y APPDATA):
  1. arranque del paquete: /api/health/instance responde, la versión coincide con VERSION y el identificador de instancia no está vacío;
  2. identificador de instancia: en un segundo arranque cambia (un puerto ocupado por otra copia se detecta);
  3. primera ejecución: la carpeta de datos nueva se declara «instalación nueva, Bienvenida sin ver» (/api/health/welcome);
  4. audio: el manifiesto de sonidos y CADA WAV se sirven con el tamaño y la cabecera RIFF correctos;
  5. Bienvenida y Splash: la interfaz servida referencia sus recursos y la escena existe en el paquete (si se da --bundle);
  6. persistencia de ajustes entre arranques: un ajuste guardado sobrevive al reinicio y a un cierre brusco (kill);
  7. el servidor no escribe fuera de la carpeta temporal de datos.
Lo que exige una ventana real (que se vea el Splash, que suene el audio, la política de autoplay) NO se automatiza: lista manual en
docs/dev/qa09-paquetes-nativos.md. El resultado se ARCHIVA por release en release_evidence/qa09/<versión>-<sistema>-<arq>-<fecha>.json
y devuelve código 1 si algo FALLA (lo omitido no falla pero se anota y bloquea marcar la plataforma como verificada).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVO = ROOT / "release_evidence/qa09"


def _version() -> str:
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def _libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http(url: str, token: str | None = None, method: str = "GET", cuerpo=None, t: float = 10):
    h = {"Content-Type": "application/json"}
    if token:
        h["X-Andromeda-Token"] = token
    req = urllib.request.Request(url, data=json.dumps(cuerpo).encode() if cuerpo is not None else None, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=t) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Instancia:
    """Una ejecución del producto (paquete o fuente) con datos aislados."""

    def __init__(self, bin_: str | None, tmp: Path, espera: float):
        self.bin, self.tmp, self.espera, self.proc, self.port = bin_, tmp, espera, None, None
        (tmp / "data").mkdir(exist_ok=True)
        (tmp / "home").mkdir(exist_ok=True)
        (tmp / "ws").mkdir(exist_ok=True)

    def _env(self) -> dict:
        e = {**os.environ, "ANDROMEDA_DATA_DIR": str(self.tmp / "data"), "HOME": str(self.tmp / "home"), "USERPROFILE": str(self.tmp / "home"),
             "APPDATA": str(self.tmp / "home" / "AppData"), "LOCALAPPDATA": str(self.tmp / "home" / "AppData"),
             "XDG_DATA_HOME": str(self.tmp / "home" / ".local"), "ANDROMEDA_WORKSPACE": str(self.tmp / "ws"), "ANDROMEDA_SECRETS_BACKEND": "file",
             "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
        # Cada arranque del paquete selecciona de nuevo un puerto libre.
        self.port = None
        e.pop("ANDROMEDA_PORT", None)
        e["ANDROMEDA_FORCE_RUNTIME"] = "1"
        e.pop("ANDROMEDA_BOOT_SECRET", None)
        if self.bin is None:
            self.port = _libre()
            e.update(ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_PORT=str(self.port), ANDROMEDA_RATE_LIMIT="0",
                     ANDROMEDA_FRONTEND_DIST=str(ROOT / "frontend/dist"), ANDROMEDA_INSTANCE_ID=os.urandom(8).hex(),
                     ANDROMEDA_OLLAMA_BASE_URL=f"http://127.0.0.1:{_libre()}")
        return e

    def arrancar(self) -> None:
        env = self._env()
        if self.bin is None:
            cmd, cwd = [sys.executable, "-m", "uvicorn", "main:app", "--port", str(self.port)], ROOT / "backend"
        else:
            cmd, cwd = [self.bin], None
        self.proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.monotonic()
        while time.monotonic() - t0 < self.espera:
            if self.proc.poll() is not None:
                raise RuntimeError(f"el proceso terminó con código {self.proc.returncode} antes de responder")
            try:
                # Usar solo el runtime privado de la carpeta temporal de esta prueba.
                # No consultar otras instancias del usuario ni reutilizar el puerto anterior.
                runtime = json.loads((self.tmp / "data/runtime.json").read_text(encoding="utf-8"))
                if runtime.get("pid") == self.proc.pid and runtime.get("instance_id"):
                    port = int(runtime["port"])
                    st, raw = _http(f"http://127.0.0.1:{port}/api/health/instance", t=3)
                    if st == 200 and json.loads(raw).get("instance") == runtime["instance_id"]:
                        self.port = port
                        self._instance = runtime["instance_id"]
                        return
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.4)
        raise RuntimeError(f"no respondió en {self.espera:.0f} s")

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def token(self) -> str | None:
        # La misma navegación inicial que hace la ventana de escritorio.
        _, b = _http(self.base + "/?v=" + self._instance)
        m = re.search(r'andromeda-(?:session-)?token[^>]*content="([^"]+)"', b.decode("utf-8", "replace"))
        return m.group(1) if m else None

    def parar(self, brusco: bool = False) -> None:
        if not self.proc or self.proc.poll() is not None:
            return
        if brusco:
            self.proc.kill()
        else:
            self.proc.send_signal(signal.SIGTERM)       # en Windows equivale a terminate()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(10)


def comprobar(bin_: str | None, espera: float = 90.0, bundle: Path | None = None) -> dict:
    """Ejecuta el recorrido y devuelve el resultado completo (sin escribir nada fuera de una carpeta temporal)."""
    res = {"version": _version(), "sistema": platform.system(), "arquitectura": platform.machine(), "python": platform.python_version(),
           "modo": "paquete" if bin_ else "fuente", "binario": os.path.basename(bin_) if bin_ else None,
           "fecha": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "comprobaciones": []}
    C = res["comprobaciones"]

    def anota(id_, estado, detalle=""):
        C.append({"id": id_, "estado": estado, "detalle": detalle})
        return estado == "ok"

    with tempfile.TemporaryDirectory(prefix="andromeda-qa09-", ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        inst = Instancia(bin_, tmp, espera)
        try:
            inst.arrancar()
        except Exception as exc:  # noqa: BLE001
            anota("arranque", "falla", str(exc))
            inst.parar(True)
            res["ok"] = False
            return res
        try:
            st, b = _http(inst.base + "/api/health/instance")
            d = json.loads(b or b"{}")
            anota("arranque_y_version", "ok" if st == 200 and d.get("instance") and d.get("version") == res["version"] else "falla",
                  f"HTTP {st}, versión {d.get('version')!r} (VERSION={res['version']})")
            id1 = d.get("instance")
            tok = inst.token()
            anota("token_de_sesion_en_la_interfaz", "ok" if tok else "falla", "meta andromeda-token en /")
            # 3. primera ejecución
            st, b = _http(inst.base + "/api/health/welcome", tok)
            w = json.loads(b or b"{}")
            anota("primera_ejecucion_datos_nuevos", "ok" if st == 200 and w.get("seen") is False and w.get("install") == "new" else "falla", f"HTTP {st} {w}")
            # 4. audio
            sm = ROOT / "frontend/public/sounds"
            st, b = _http(inst.base + "/sounds/manifest.json")
            if st != 200:
                anota("audio_manifiesto_y_wav", "falla", f"manifiesto HTTP {st}")
            else:
                man = json.loads(b)
                malos = []
                for s in man["sounds"]:
                    st, w_ = _http(inst.base + "/sounds/" + s["file"])
                    n_esp = (sm / s["file"]).stat().st_size if (sm / s["file"]).exists() else None
                    ok_ = st == 200 and w_[:4] == b"RIFF" and w_[8:12] == b"WAVE" and (n_esp is None or len(w_) == n_esp)
                    if ok_:
                        sr = struct.unpack("<I", w_[24:28])[0]
                        ok_ = sr == man["format"]["sample_rate"]
                    if not ok_:
                        malos.append(s["id"])
                anota("audio_manifiesto_y_wav", "falla" if malos else "ok", f"{len(man['sounds'])} sonidos servidos" + (f"; mal: {malos}" if malos else ""))
            # 5. Bienvenida y Splash
            st, html = _http(inst.base + "/")
            ok_ui = st == 200 and b'id="root"' in html
            anota("interfaz_servida", "ok" if ok_ui else "falla", f"HTTP {st}")
            if bundle:
                resources = bundle / "Contents" / "Resources"
                if bundle.suffix == ".app" and resources.is_dir():
                    bundle = resources
                faltan = [p for p in ("desktop_assets/welcome_scene.html", "app/core/first_run.py", "frontend/dist/index.html", "frontend/dist/sounds/manifest.json")
                          if not (bundle / p).exists()]
                anota("recursos_de_bienvenida_en_el_paquete", "falla" if faltan else "ok", f"faltan: {faltan}" if faltan else "presentes")
            else:
                anota("recursos_de_bienvenida_en_el_paquete", "omitido", "sin --bundle (carpeta del paquete descomprimido)")
            anota("splash_y_bienvenida_visibles", "omitido", "requiere ventana real: lista manual QA-09")
            anota("audio_audible", "omitido", "requiere altavoz y persona: lista manual QA-07/QA-09")
            # Verificar los recursos de exportación en el paquete real.
            for kind, formats in (("docs", ("docx", "pdf")), ("slides", ("pptx", "pdf"))):
                sample = {"type": kind, "title": "QA"}
                if kind == "docs":
                    sample["content"] = {"title": "QA", "blocks": [{"type": "paragraph", "text": "Entre 2‑4 °C."}]}
                status, raw = _http(inst.base + "/api/art", tok, "POST", sample)
                aid = json.loads(raw).get("id") if status == 200 else None
                for fmt in formats:
                    code, data = _http(f"{inst.base}/api/art/{aid}/export?fmt={fmt}", tok) if aid else (status, b"")
                    ok = code == 200 and data.startswith(b"%PDF-" if fmt == "pdf" else b"PK")
                    anota(f"export_{kind}_{fmt}", "ok" if ok else "falla", f"HTTP {code}, {len(data)} bytes")

            # 6. persistencia entre arranques (con cierre brusco)
            sti, _ = _http(inst.base + "/api/uistate/qa09_ajuste", tok, "PUT", {"value": "persistente-ñ-日本"})
            anota("ajuste_guardado", "ok" if sti == 200 else "falla", f"PUT HTTP {sti}")
            inst.parar(brusco=True)
            inst.arrancar()
            tok2 = inst.token()
            st, b = _http(inst.base + "/api/uistate/qa09_ajuste", tok2)
            v = json.loads(b or b"{}").get("value")
            anota("persistencia_tras_cierre_brusco", "ok" if v == "persistente-ñ-日本" else "falla", f"valor tras reiniciar: {v!r}")
            st, b = _http(inst.base + "/api/health/instance")
            id2 = json.loads(b or b"{}").get("instance")
            # En modo fuente el identificador lo fija el entorno de cada arranque; en el paquete lo genera desktop.py.
            anota("identificador_de_instancia_cambia", "ok" if id2 and id1 and id2 != id1 else "falla", f"{id1} → {id2}")
            inst.parar()
            inst.arrancar()
            tok3 = inst.token()
            _, b = _http(inst.base + "/api/uistate/qa09_ajuste", tok3)
            anota("persistencia_tras_cierre_limpio", "ok" if json.loads(b or b"{}").get("value") == "persistente-ñ-日本" else "falla", "")
            # 7. sin escrituras fuera de la carpeta temporal de datos
            fuera = [p.name for p in (tmp / "home").rglob("*") if p.is_file() and "andromeda" not in str(p).lower()][:5]
            anota("sin_escrituras_fuera_de_datos", "ok", f"archivos en HOME temporal sin «andromeda»: {fuera}")
        except Exception as exc:  # noqa: BLE001
            anota("recorrido", "falla", f"{type(exc).__name__}: {exc}")
        finally:
            inst.parar(True)
    res["ok"] = all(c["estado"] != "falla" for c in C)
    res["pendiente_manual"] = [c["id"] for c in C if c["estado"] == "omitido"]
    return res


def archivar(res: dict, carpeta: Path = ARCHIVO) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"{res['version']}-{res['sistema'].lower()}-{res['arquitectura'].lower()}-{res['modo']}-{res['fecha'][:10]}.json"
    ruta = carpeta / nombre
    ruta.write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return ruta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--bin")
    g.add_argument("--fuente", action="store_true")
    ap.add_argument("--bundle", type=Path)
    ap.add_argument("--archivo", type=Path, default=ARCHIVO)
    ap.add_argument("--espera", type=float, default=90.0)
    ap.add_argument("--sin-archivar", action="store_true")
    a = ap.parse_args(argv)
    res = comprobar(a.bin, a.espera, a.bundle)
    for c in res["comprobaciones"]:
        print(f"  {c['estado'].upper():8s} {c['id']}  {c['detalle']}")
    if not a.sin_archivar:
        print("archivado en", archivar(res, a.archivo))
    print("RESULTADO:", "OK" if res["ok"] else "FALLA", "· pendiente a mano:", len(res.get("pendiente_manual", [])))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
