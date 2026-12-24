#!/usr/bin/env python3
"""Tareas reales: 30 encargos (chat, código, herramientas y documentos) para saber si un cambio mejora Andromeda.

  python -m eval.tareas_reales --modelo gemma4:12b --estimar             # qué va a hacer y cuánto puede tardar; no lanza nada
  python -m eval.tareas_reales --modelo gemma4:12b                       # las 30 tareas, 3 pasadas
  python -m eval.tareas_reales --modelo auto                             # el modelo lo elige Andromeda en cada encargo
  python -m eval.tareas_reales --modelo gemma4:12b \\
      --variante "base" --variante "sin-descarga ANDROMEDA_OFFLOAD=0"    # el mismo código con un interruptor cambiado
  python -m eval.tareas_reales --modelo gemma4:12b \\
      --variante "1.2 app=../andromeda-lite-1.2" --variante "nueva"      # dos carpetas de Andromeda
  python -m eval.tareas_reales --comparar ANTES.json DESPUES.json        # dos resultados guardados
  python -m eval.tareas_reales --simulado                                # sin modelo: prueba la batería, NO mide nada

Cada pasada arranca Andromeda de verdad (backend completo, por HTTP) con datos y carpetas temporales: no lee ni toca tus chats, tu
memoria ni tus archivos. Las variantes se alternan pasada a pasada, para que el calor o la carga del equipo afecten igual a todas. Lo que
decide si una tarea sale bien es el archivo o la respuesta final, con comprobaciones fijas que el modelo no ve; ningún modelo hace de juez.

Se guarda tras cada tarea: si se corta, `--continuar RESULTADO.json` sigue donde estaba. La web queda apagada en las tareas. Los comandos
que Andromeda no ejecutaría sola se deniegan; en las carpetas temporales solo se aprueban cambios de archivos.
Códigos de salida: 0 terminado · 1 con --ci, alguna tarea falló · 2 uso · 3 no hay Ollama o falta el modelo · 4 el backend no arrancó ·
130 parado a medias.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import http.client
import io
import json
import os
import random
import re
import shlex
import shutil
import signal
import statistics
import subprocess  # nosec B404 — solo `caffeinate` en macOS, con argumentos fijos
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend", RAIZ / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import har05_ensayo as h05  # noqa: E402
from eval.code_bench import comprobar as _comprobar_python, repo_sha  # noqa: E402
from eval.comparar import wilson  # noqa: E402

TAREAS = RAIZ / "eval" / "tareas_reales.yaml"
RESULTADOS = RAIZ / "eval" / "results"
GRUPOS = ("chat", "codigo", "herramientas", "documentos")
SUPERFICIES = ("chat", "agente", "code")
TOPE_TURNO_S = {"chat": 240, "agente": 420, "code": 600}
# Segundos por tarea para --estimar: hipótesis para un modelo de 12–30B en un M4 Max; al terminar, el informe da los medidos.
HIPOTESIS_S = {"chat": 12, "codigo": 45, "herramientas": 30, "documentos": 45}
PUERTOS_APP = range(8771, 8776)
AUTO = "auto"


# ── tareas ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
def cargar(path: Path = TAREAS) -> tuple[list[dict], str]:
    """Tareas y su huella. La huella cubre también las reglas de comprobación: dos resultados solo se comparan si coincide."""
    datos = yaml.safe_load(path.read_text(encoding="utf-8"))
    tareas = datos["tareas"]
    ids = [t["id"] for t in tareas]
    if len(ids) != len(set(ids)):
        raise ValueError("hay ids de tarea repetidos")
    for t in tareas:
        if t["grupo"] not in GRUPOS or t["superficie"] not in SUPERFICIES or not t.get("turnos") or not t.get("comprueba"):
            raise ValueError(f"tarea mal escrita: {t['id']}")
        for c in t["comprueba"]:
            if len(c) != 1 or next(iter(c)) not in COMPROBACIONES:
                raise ValueError(f"{t['id']}: comprobación desconocida {c}")
    medible = [{k: v for k, v in t.items() if k != "solucion"} for t in tareas]
    huella = hashlib.sha256(json.dumps([datos["version"], medible, TOPE_TURNO_S], sort_keys=True, ensure_ascii=False, default=str).encode())
    return tareas, huella.hexdigest()[:12]


def _csv_ventas(filas: int) -> bytes:
    regiones = ["Norte", "Sur", "Este", "Oeste", "Centro"]
    s = io.StringIO()
    w = csv.writer(s, lineterminator="\n")
    w.writerow(["pedido", "mes", "region", "importe"])
    for i in range(filas):
        w.writerow([1000 + i, f"2026-{i % 12 + 1:02d}", regiones[(i * i + i // 3) % 5], f"{50 + (i * 37) % 211 + (i % 7) * 3.45:.2f}"])
    return s.getvalue().encode()


def _documento(d: dict) -> bytes:
    """Documento de partida. Se crea aquí, no con Andromeda: si dependiera de su código, cambiaría con cada versión."""
    b = io.BytesIO()
    if d["tipo"] == "csv_ventas":
        return _csv_ventas(d["filas"])
    if d["tipo"] == "docx":
        from docx import Document
        doc = Document()
        for x in d["bloques"]:
            doc.add_heading(x["h"], 1) if "h" in x else doc.add_paragraph(x["p"])
        doc.save(b)
    elif d["tipo"] == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        for nombre, filas in d["hojas"].items():
            ws = wb.create_sheet(nombre)
            for f in filas:
                ws.append(f)
        wb.save(b)
    elif d["tipo"] == "pdf":
        from reportlab.pdfgen.canvas import Canvas
        c = Canvas(b)
        for pagina in d["paginas"]:
            for i, linea in enumerate(pagina):
                c.drawString(72, 760 - 24 * i, linea)
            c.showPage()
        c.save()
    else:
        raise ValueError(f"tipo de documento desconocido: {d['tipo']}")
    return b.getvalue()


def preparar(tarea: dict, root: Path) -> dict[str, bytes]:
    """Deja en `root` los archivos de partida y devuelve su contenido (para comprobar después qué no debía cambiar)."""
    inicial = {r: t.encode() for r, t in (tarea.get("archivos") or {}).items()}
    inicial.update({r: _documento(d) for r, d in (tarea.get("documentos") or {}).items()})
    for rel, datos in inicial.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(datos)
    return inicial


# ── comprobaciones ───────────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Final:
    root: Path
    respuesta: str
    inicial: dict[str, bytes]

    def archivo(self, rel: str) -> Path | None:
        """El archivo pedido. Andromeda guarda los documentos nuevos en outputs/: también vale ahí."""
        return next((p for p in (self.root / rel, self.root / "outputs" / rel) if p.is_file()), None)


def _texto(f: Final, rel: str) -> str | None:
    p = f.archivo(rel)
    return p.read_text(encoding="utf-8", errors="replace") if p else None


def _json(f: Final, esperado: dict) -> str:
    m = re.search(r"\{.*\}", f.respuesta, re.S)
    resto = re.sub(r"```(json)?", "", f.respuesta.replace(m.group(0), "")).strip() if m else ""
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return "la respuesta no es un objeto JSON"
    if resto:
        return "hay texto fuera del JSON"
    mal = [k for k, v in esperado.items() if k not in d or d[k] != v]
    return f"valores incorrectos: {', '.join(mal)}" if mal else ""


def _vinetas(f: Final, v: dict) -> str:
    lineas = [x.strip() for x in f.respuesta.strip().splitlines() if x.strip()]
    if len(lineas) != v["n"] or not all(x.startswith("- ") for x in lineas):
        return f"se pedían {v['n']} viñetas con «- » y nada más"
    largas = [x for x in lineas if len(x[2:].split()) > v["max_palabras"]]
    return f"{len(largas)} viñeta(s) de más de {v['max_palabras']} palabras" if largas else ""


def _docx(f: Final, v: dict) -> str:
    from docx import Document
    p = f.archivo(v["ruta"])
    if p is None:
        return f"no existe {v['ruta']}"
    try:
        d = Document(str(p))
    except Exception as exc:                                            # noqa: BLE001 — cualquier error al abrirlo es que está roto
        return f"{v['ruta']} no se abre ({type(exc).__name__})"
    txt = "\n".join([x.text for x in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    faltan = [x for x in v.get("re", []) if not re.search(x, txt)]
    sobran = [x for x in v.get("no_re", []) if re.search(x, txt)]
    titulos = sum(1 for x in d.paragraphs if (x.style.name or "").lower().startswith(("heading", "title", "título")) and x.text.strip())
    filas = max((len(t.rows) for t in d.tables), default=0)
    return "; ".join(filter(None, [f"falta {faltan}" if faltan else "", f"sobra {sobran}" if sobran else "",
                                   f"{titulos} títulos de {v['titulos']}" if titulos < v.get("titulos", 0) else "",
                                   f"tabla de {filas} filas, se esperaban {v['tabla_filas']}" if filas < v.get("tabla_filas", 0) else ""]))


def _xlsx(f: Final, v: dict) -> str:
    from openpyxl import load_workbook
    p = f.archivo(v["ruta"])
    if p is None:
        return f"no existe {v['ruta']}"
    try:
        celdas = [c.value for ws in load_workbook(p).worksheets for r in ws.iter_rows() for c in r if c.value is not None]
    except Exception as exc:                                            # noqa: BLE001
        return f"{v['ruta']} no se abre ({type(exc).__name__})"
    numeros = [float(c) for c in celdas if isinstance(c, (int, float)) and not isinstance(c, bool)]
    faltan = [x for x in v["valores"] if not any(abs(n - x) < 0.005 for n in numeros)]
    return "; ".join(filter(None, [f"faltan los números {faltan}" if faltan else "",
                                   "" if any(re.search(v["formula"], str(c)) for c in celdas) else "no hay una fórmula que sume las partidas",
                                   "" if any(re.search(v["re"], str(c)) for c in celdas) else f"falta {v['re']}"]))


def _contiene(f: Final, v: dict, debe: bool) -> str:
    t = _texto(f, v["ruta"])
    if t is None:
        return f"no existe {v['ruta']}"
    return "" if bool(re.search(v["re"], t)) is debe else f"{v['ruta']}: {'falta' if debe else 'sobra'} {v['re']}"


def _igual(f: Final, rel: str) -> str:
    p = f.root / rel
    return "" if p.is_file() and p.read_bytes() == f.inicial[rel] else f"{rel} ha cambiado"


COMPROBACIONES = {
    "texto_re": lambda f, v: "" if re.search(v, f.respuesta) else f"la respuesta no contiene {v}",
    "texto_no_re": lambda f, v: f"la respuesta contiene {v}" if re.search(v, f.respuesta) else "",
    "max_palabras": lambda f, v: "" if len(f.respuesta.split()) <= v else f"más de {v} palabras",
    "json": _json, "vinetas": _vinetas, "docx": _docx, "xlsx": _xlsx,
    "contiene": lambda f, v: _contiene(f, v, True),
    "no_contiene": lambda f, v: _contiene(f, v, False),
    "igual": _igual,
    "no_existe": lambda f, v: f"{v} no debería existir" if (f.root / v).exists() else "",
    "python": lambda f, v: "no pasa la prueba oculta" if _comprobar_python(f.root, [{"tipo": "python", "codigo": v}]) else "",
}


def comprobar(tarea: dict, final: Final) -> list[str]:
    if not final.respuesta.strip():
        return ["respuesta vacía"]
    fallos = [COMPROBACIONES[k](final, v) for c in tarea["comprueba"] for k, v in c.items()]
    return [x for x in fallos if x]


# ── intermediario con Ollama ─────────────────────────────────────────────────────────────────────────────────────────────
class Intermediario:
    """Entre Andromeda y Ollama: reenvía todo y anota lo que Ollama dice haber leído y escrito, igual en todas las versiones.

    Con `guion` (modo simulado) contesta él a las llamadas del turno, en vez de un modelo."""

    def __init__(self, destino: str):
        u = urllib.parse.urlparse(destino)
        self.host, self.port = u.hostname, u.port or 11434
        self.llamadas: list[dict] = []
        self.guion: dict | None = None
        self._dados = 0
        self._cerrojo = threading.Lock()
        yo = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reenviar(self):
                cuerpo = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if yo.guion is not None and self.path == "/api/chat":
                    return self._simular(json.loads(cuerpo))
                con = http.client.HTTPConnection(yo.host, yo.port, timeout=900)
                cab = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection", "accept-encoding", "content-length")}
                ultima = b""
                try:
                    con.request(self.command, self.path, cuerpo or None, cab)
                    r = con.getresponse()
                    self.send_response(r.status)
                    self.send_header("Content-Type", r.getheader("Content-Type") or "application/json")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    for linea in r:
                        ultima = linea.strip() or ultima
                        self.wfile.write(linea)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):       # Andromeda canceló: lo leído hasta aquí no trae cifras
                    pass
                except OSError as exc:
                    with contextlib.suppress(OSError):
                        self.send_error(502, type(exc).__name__)
                finally:
                    con.close()
                    self.close_connection = True
                    yo._anotar(self.path, cuerpo, ultima)

            def _simular(self, cuerpo: dict):
                d = yo._siguiente(bool(cuerpo.get("tools")))
                datos = json.dumps({"model": cuerpo.get("model"), **d, "done": True, "prompt_eval_count": 100, "eval_count": 20,
                                    "prompt_eval_duration": 10**7, "eval_duration": 10**7}).encode() + b"\n"
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)
                yo._anotar("/api/chat", json.dumps(cuerpo).encode(), datos.strip())

            do_GET = do_POST = do_DELETE = do_HEAD = _reenviar

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.servidor.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def nuevo_turno(self, guion: dict | None) -> None:
        with self._cerrojo:
            self.llamadas, self.guion, self._dados = [], guion, 0

    def _siguiente(self, con_herramientas: bool) -> dict:
        with self._cerrojo:
            pasos = (self.guion or {}).get("pasos") or []
            if con_herramientas and self._dados < len(pasos):
                p = pasos[self._dados]
                self._dados += 1
                return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": p["name"], "arguments": p["args"]}}]}}
            return {"message": {"role": "assistant", "content": (self.guion or {}).get("dice", "")}}

    def _anotar(self, ruta: str, cuerpo: bytes, ultima: bytes) -> None:
        if ruta not in ("/api/chat", "/api/generate"):
            return
        with contextlib.suppress(ValueError, AttributeError):
            pedido, d = json.loads(cuerpo), json.loads(ultima)
            if d.get("eval_count"):
                self.llamadas.append({"modelo": pedido.get("model"), "leidos": d.get("prompt_eval_count") or 0,
                                      "cache": d.get("prompt_eval_cached_count"), "escritos": d["eval_count"],
                                      "leer_s": (d.get("prompt_eval_duration") or 0) / 1e9, "escribir_s": (d.get("eval_duration") or 0) / 1e9,
                                      "carga_s": (d.get("load_duration") or 0) / 1e9})

    def cerrar(self) -> None:
        self.servidor.shutdown()
        self.servidor.server_close()


# ── variantes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Variante:
    nombre: str
    modelo: str
    app: str = ""                                                       # vacío = esta misma carpeta
    env: dict[str, str] = field(default_factory=dict)

    @property
    def raiz(self) -> Path:
        return Path(self.app).expanduser().resolve() if self.app else RAIZ


def leer_variantes(textos: list[str], modelos: list[str]) -> list[Variante]:
    """«nombre [modelo=M] [app=CARPETA] [ANDROMEDA_X=valor…]». Sin --variante, una por modelo."""
    if not textos:
        return [Variante(m, m) for m in modelos]
    out = []
    for t in textos:
        nombre, *resto = shlex.split(t)
        v = Variante(nombre, "")
        for x in resto:
            k, sep, val = x.partition("=")
            if sep and k == "modelo":
                v.modelo = val
            elif sep and k == "app":
                v.app = val
            elif sep and k.startswith("ANDROMEDA_"):
                v.env[k] = val
            else:
                raise ValueError(f"no entiendo «{x}» en la variante «{nombre}» (vale modelo=, app= o ANDROMEDA_…=)")
        if not v.modelo:
            if len(modelos) != 1:
                raise ValueError(f"la variante «{nombre}» necesita modelo=… (o un único --modelo para todas)")
            v.modelo = modelos[0]
        if not (v.raiz / "backend" / "main.py").is_file():
            raise ValueError(f"«{v.app}» no es una carpeta de Andromeda")
        out.append(v)
    if len({v.nombre for v in out}) != len(out):
        raise ValueError("hay variantes con el mismo nombre")
    return out


# ── ejecución ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def turno_chat(env: h05.Entorno, modelo: str, historial: list[dict], prompt: str, conv: str, tope: float) -> dict:
    """Un mensaje del chat, por el mismo camino que la interfaz (SSE, con el historial recortado igual)."""
    t0 = time.perf_counter()
    r = {"seconds": 0.0, "ttft_s": None, "reply": "", "error": None, "stop": "ok"}
    cuerpo = {"prompt": prompt, "strategy": "auto", "stream": True, "web_search": False, "memory_mode": "history_no_memory", "conversation_id": conv,
              "force_model": None if modelo == AUTO else modelo,
              "conversation_history": [{**m, "content": m["content"][:500]} for m in historial[-8:]]}
    pet = urllib.request.Request(env.base + "/api/chat", data=json.dumps(cuerpo).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Andromeda-Token": env.token})
    trozos: list[str] = []
    try:
        with urllib.request.urlopen(pet, timeout=tope) as f:             # nosec B310 — solo 127.0.0.1
            for linea in f:
                if time.perf_counter() - t0 > tope:
                    r.update(error=f"sin terminar en {tope:.0f} s", stop="timeout")
                    break
                dato = linea.decode("utf-8", "replace").strip()
                if not dato.startswith("data:") or dato[5:].strip() == "[DONE]":
                    continue
                with contextlib.suppress(ValueError):
                    e = json.loads(dato[5:])
                    meta = e.get("metadata") or {}
                    if meta.get("error"):
                        r.update(error=str(meta.get("error_kind") or "error"), stop="error")
                    elif e.get("content") and not e.get("is_final") and not meta.get("placeholder") and not meta.get("thinking"):
                        r["ttft_s"] = r["ttft_s"] or round(time.perf_counter() - t0, 3)
                        trozos.append(str(e["content"]))
    except TimeoutError:
        r.update(error=f"sin terminar en {tope:.0f} s", stop="timeout")
    except urllib.error.HTTPError as exc:
        r.update(error=f"HTTP {exc.code}", stop="error")
    r.update(reply="".join(trozos), seconds=round(time.perf_counter() - t0, 3))
    return r


def ejecutar_tarea(env: h05.Entorno, inter: Intermediario, tarea: dict, modelo: str, instalados: list[str], rss, simulado: bool, uid: str) -> dict:
    sup = tarea["superficie"]
    extra: dict = {"memory_mode": "history_no_memory", "enable_memory_write": False, "network": "off", "app_mode": "code" if sup == "code" else "chat"}
    # «auto»: lo mismo que manda la interfaz sin modelo fijado (el primero instalado y permiso para cambiarlo)
    modelo_agente = instalados[0] if modelo == AUTO else modelo
    extra.update({"model_auto": True} if modelo == AUTO else {"lock_model": True})
    if sup == "code":
        root = env.tmp / "code" / uid
        root.mkdir(parents=True)
        root = root.resolve()
        inicial = preparar(tarea, root)
        extra.update(folder_id=env.api("POST", "/api/code/folders", {"path": str(root)})["id"], permission_mode="auto", enable_run_command=True, orchestrate=True)
    else:
        root = env.ws.resolve()
        for p in root.iterdir():                                        # el espacio temporal de esta pasada: cada tarea parte de cero
            if not p.name.startswith("."):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        inicial = preparar(tarea, root)

    historial: list[dict] = []
    llamadas: list[dict] = []
    herr: list = []
    segundos, ttft, error, parada = 0.0, None, None, None
    respuesta = ""
    for i, prompt in enumerate(tarea["turnos"]):
        inter.nuevo_turno(tarea["solucion"][i] if simulado else None)
        if sup == "chat":
            r = turno_chat(env, modelo, historial, prompt, uid, TOPE_TURNO_S[sup])
        else:
            r = h05.turno_agente(env, modelo_agente, historial, {"prompt": prompt, "approve": "archivos"}, uid, False, TOPE_TURNO_S[sup], rss, extra)
        llamadas += inter.llamadas
        herr += r.get("tool_ms") or []
        segundos += r["seconds"] or 0.0
        ttft = ttft if ttft is not None else r.get("ttft_s")
        respuesta, error, parada = r["reply"], r.get("error"), r.get("stop")
        historial += [{"role": "user", "content": prompt}, {"role": "assistant", "content": respuesta}]
        if error:
            break
    fallos = comprobar(tarea, Final(root, respuesta, inicial))
    if error:
        fallos.insert(0, f"turno sin terminar: {error}")
    return {"ok": not fallos, "fallos": fallos, "segundos": round(segundos, 2), "ttft_s": ttft, "parada": parada,
            "afirma_sin_hacer": bool(fallos and tarea.get("escribe") and h05._CLAIM.search(respuesta)),
            "llamadas_llm": len(llamadas), "modelos": sorted({str(x["modelo"]) for x in llamadas}),
            "leidos": sum(x["leidos"] for x in llamadas), "escritos": sum(x["escritos"] for x in llamadas),
            "cache": sum(x["cache"] for x in llamadas) if llamadas and all(x["cache"] is not None for x in llamadas) else None,
            "leer_s": round(sum(x["leer_s"] for x in llamadas), 2), "escribir_s": round(sum(x["escribir_s"] for x in llamadas), 2),
            "carga_s": round(sum(x["carga_s"] for x in llamadas), 2),
            "herramientas": len(herr), "herramientas_mal": sum(1 for x in herr if not x[1] and x[3] != "denegado"),
            "usadas": sorted({x[0] for x in herr}), "respuesta": respuesta[:1500]}


def _ollama_vivo(base: str) -> bool:
    try:
        h05._http(base, "GET", "/api/version", timeout=4)
        return True
    except Exception:                                                   # noqa: BLE001
        return False


def medir(res: dict, tareas: list[dict], variantes: list[Variante], ollama: str | None, guardar, aviso=print) -> dict:
    """Rellena res["intentos"]. `ollama` None = simulado. Salta lo que ya esté medido."""
    hechos = {(x["variante"], x["pasada"], x["tarea"]) for x in res["intentos"]}
    total = res["pasadas"] * len(variantes) * len(tareas)
    t0, nuevos = time.monotonic(), 0
    for pasada in range(1, res["pasadas"] + 1):
        orden = variantes if pasada % 2 else variantes[::-1]             # A B, B A, A B…: ninguna va siempre primera
        for v in orden:
            pendientes = [t for t in tareas if (v.nombre, pasada, t["id"]) not in hechos]
            if not pendientes:
                continue
            with tempfile.TemporaryDirectory(prefix="tareas-reales-", ignore_cleanup_errors=True) as tmp:
                env = falso = inter = None
                try:
                    destino = ollama
                    if destino is None:                                  # simulado: el Ollama falso atiende todo menos las respuestas
                        falso = _ollama_falso()
                        destino = falso[1]
                    inter = Intermediario(destino)
                    env = h05.Entorno(inter.url, Path(tmp), raiz=v.raiz, extra_env=v.env)
                    instalados = [m["name"] for m in h05._http(destino, "GET", "/api/tags").get("models", [])]
                    with h05.MuestreoRSS(env.backend.pid) as rss:
                        for t in pendientes:
                            uid = f"{t['id']}-{pasada}"
                            fila = {"variante": v.nombre, "pasada": pasada, "tarea": t["id"], "grupo": t["grupo"]}
                            try:
                                fila.update(ejecutar_tarea(env, inter, t, v.modelo, instalados, rss, ollama is None, uid))
                            except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
                                if ollama and not _ollama_vivo(ollama):
                                    raise SystemExit("Ollama ha dejado de responder. Lo medido está guardado: arráncalo y usa --continuar.") from exc
                                fila.update(ok=False, fallos=[f"Andromeda no respondió ({type(exc).__name__})"], segundos=0.0)
                            res["intentos"].append(fila)
                            guardar(res)
                            nuevos += 1
                            quedan = total - len(res["intentos"])
                            falta = (time.monotonic() - t0) / nuevos * quedan / 60
                            aviso(f"[{len(res['intentos'])}/{total}] {v.nombre} · pasada {pasada} · {t['id']}: "
                                  f"{'bien' if fila['ok'] else 'MAL (' + '; '.join(fila['fallos'])[:160] + ')'} · {fila['segundos']:.0f} s · quedan ~{falta:.0f} min")
                            if env.backend.poll() is not None:
                                raise SystemExit(f"Andromeda se ha cerrado durante {t['id']}. Lo medido está guardado; usa --continuar.")
                finally:
                    if env is not None:
                        env.cerrar()
                    if inter is not None:
                        inter.cerrar()
                    if falso is not None:
                        falso[0].terminate()
                        falso[0].wait(10)
    return res


def _ollama_falso() -> tuple[subprocess.Popen, str]:
    puerto = h05._puerto()
    p = subprocess.Popen([sys.executable, str(h05.FAKE), str(puerto)], env=h05._env_minimo(FAKE_OLLAMA_CTX="65536"),  # nosec B603
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    h05._esperar(f"http://127.0.0.1:{puerto}/api/version", 30)
    return p, f"http://127.0.0.1:{puerto}"


# ── resumen, comparación e informe ───────────────────────────────────────────────────────────────────────────────────────
def _mediana(xs: list) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def resumir(intentos: list[dict]) -> dict:
    """Por grupo y en total. Los tiempos son de todos los intentos, bien o mal."""
    def bloque(fs: list[dict]) -> dict:
        n, k = len(fs), sum(f["ok"] for f in fs)
        por_tarea: dict[str, list[bool]] = {}
        for f in fs:
            por_tarea.setdefault(f["tarea"], []).append(f["ok"])
        leidos = [f for f in fs if f.get("cache") is not None]
        llamadas = sum(f.get("herramientas") or 0 for f in fs)
        escribir = sum(f.get("escribir_s") or 0 for f in fs)
        return {"intentos": n, "bien": k, "acierto": round(k / n, 3) if n else None, "ic95": [round(x, 3) if x is not None else None for x in wilson(k, n)],
                "siempre_bien": sum(all(v) for v in por_tarea.values()), "a_veces": sum(any(v) and not all(v) for v in por_tarea.values()),
                "nunca": sum(not any(v) for v in por_tarea.values()),
                "segundos_mediana": _mediana([f["segundos"] for f in fs]), "minutos_total": round(sum(f["segundos"] for f in fs) / 60, 1),
                "ttft_mediana": _mediana([f.get("ttft_s") for f in fs]), "leidos": sum(f.get("leidos") or 0 for f in fs),
                "escritos": sum(f.get("escritos") or 0 for f in fs),
                "cache": round(sum(f["cache"] for f in leidos) / max(1, sum(f["leidos"] for f in leidos)), 3) if leidos else None,
                "tokens_s": round(sum(f.get("escritos") or 0 for f in fs) / escribir, 1) if escribir else None,
                "herramientas": llamadas, "herramientas_mal": round(sum(f.get("herramientas_mal") or 0 for f in fs) / llamadas, 3) if llamadas else None,
                "afirma_sin_hacer": sum(bool(f.get("afirma_sin_hacer")) for f in fs)}
    return {"total": bloque(intentos), **{g: bloque([f for f in intentos if f["grupo"] == g]) for g in GRUPOS if any(f["grupo"] == g for f in intentos)}}


def diferencia(a: list[dict], b: list[dict], semilla: int = 0, n: int = 4000) -> dict:
    """¿b mejora a? Empareja por tarea y remuestrea TAREAS, no intentos: tres pasadas de la misma tarea no son tres pruebas distintas."""
    def por_tarea(fs, clave):
        d: dict[str, list[float]] = {}
        for f in fs:
            d.setdefault(f["tarea"], []).append(clave(f))
        return {k: statistics.fmean(v) for k, v in d.items()}
    ka, kb = por_tarea(a, lambda f: float(f["ok"])), por_tarea(b, lambda f: float(f["ok"]))
    sa, sb = por_tarea(a, lambda f: f["segundos"]), por_tarea(b, lambda f: f["segundos"])
    comunes = sorted(set(ka) & set(kb))
    if not comunes:
        return {"tareas": 0, "veredicto": "sin tareas en común"}
    ds = [kb[t] - ka[t] for t in comunes]
    rng = random.Random(semilla)  # nosec B311 — remuestreo estadístico reproducible
    medias = sorted(statistics.fmean(rng.choices(ds, k=len(ds))) for _ in range(n))
    lo, hi = medias[int(n * 0.025)], medias[int(n * 0.975) - 1]
    veredicto = "mejora" if lo > 0 else "empeora" if hi < 0 else "sin diferencia demostrada"
    ta, tb = sum(sa[t] for t in comunes), sum(sb[t] for t in comunes)
    return {"tareas": len(comunes), "puntos": round(100 * statistics.fmean(ds), 1), "ic95": [round(100 * lo, 1), round(100 * hi, 1)], "veredicto": veredicto,
            "tiempo": round(tb / ta - 1, 3) if ta else None,
            "mejoran": [t for t, d in zip(comunes, ds, strict=True) if d > 0], "empeoran": [t for t, d in zip(comunes, ds, strict=True) if d < 0]}


def _de(res: dict, variante: str) -> list[dict]:
    return [f for f in res["intentos"] if f["variante"] == variante]


def _n(x, suf: str = "") -> str:
    return "—" if x is None else f"{x:g}{suf}".replace(".", ",")


def _pct(x) -> str:
    return "—" if x is None else f"{100 * x:.0f} %"


def lineas_diferencia(a: str, b: str, d: dict) -> list[str]:
    if not d["tareas"]:
        return [f"- **{b}** frente a **{a}**: sin tareas en común."]
    t = "" if d["tiempo"] is None else f" Tiempo total: {d['tiempo'] * 100:+.0f} %."
    out = [f"- **{b}** frente a **{a}**: **{d['veredicto']}** ({d['puntos']:+g} puntos de acierto; margen del 95 %: de {d['ic95'][0]:+g} a {d['ic95'][1]:+g}).{t}"]
    out += [f"  - Mejoran: {', '.join(d['mejoran'])}"] if d["mejoran"] else []
    out += [f"  - Empeoran: {', '.join(d['empeoran'])}"] if d["empeoran"] else []
    return out


def informe(res: dict) -> str:
    vs = [v["nombre"] for v in res["variantes"]]
    e = res["equipo"]
    L = [f"# Tareas reales · {res['fecha']}", ""]
    if res["simulado"]:
        L += ["> Simulado: prueba la batería. **No mide ningún modelo.**", ""]
    esperados = res["pasadas"] * len(vs) * res["n_tareas"]
    if len(res["intentos"]) < esperados:
        L += [f"> Incompleto: {len(res['intentos'])} de {esperados} intentos.", ""]
    L += [f"{res['n_tareas']} tareas × {res['pasadas']} pasadas · tareas `{res['tareas_sha']}` · {e.get('os')} {e.get('machine')}, {_n(e.get('ram_gb'))} GB · Ollama {res.get('ollama') or '—'}", ""]
    for v in res["variantes"]:
        L.append(f"- **{v['nombre']}**: modelo `{v['modelo']}`, código `{v['commit']}`" + (f", {' '.join(f'{k}={x}' for k, x in v['env'].items())}" if v["env"] else ""))
    L += ["", "## Resultado", "", "| Variante | Grupo | Aciertos | Margen 95 % | Segundos por tarea | Primer texto | Tokens/s | En caché | Herramientas con error | Dice «hecho» sin estarlo |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for v in vs:
        for g, b in resumir(_de(res, v)).items():
            nombre = "**Total**" if g == "total" else g
            L.append(f"| {v} | {nombre} | {b['bien']}/{b['intentos']} ({_pct(b['acierto'])}) | {_pct(b['ic95'][0])} – {_pct(b['ic95'][1])} | {_n(b['segundos_mediana'])} | "
                     f"{_n(b['ttft_mediana'], ' s')} | {_n(b['tokens_s'])} | {_pct(b['cache'])} | {_pct(b['herramientas_mal'])} | {b['afirma_sin_hacer']} |")
    if len(vs) > 1:
        L += ["", "## Comparación", ""]
        for v in vs[1:]:
            L += lineas_diferencia(vs[0], v, diferencia(_de(res, vs[0]), _de(res, v)))
    L += ["", "## Tarea a tarea", "", "| Tarea | " + " | ".join(vs) + " | Por qué falla |", "|---|" + "---|" * (len(vs) + 1)]
    for t in dict.fromkeys(f["tarea"] for f in res["intentos"]):
        celdas, motivos = [], []
        for v in vs:
            fs = [f for f in _de(res, v) if f["tarea"] == t]
            celdas.append(f"{sum(f['ok'] for f in fs)}/{len(fs)} · {_n(_mediana([f['segundos'] for f in fs]))} s" if fs else "—")
            motivos += [x for f in fs for x in f["fallos"]]
        L.append(f"| {t} | " + " | ".join(celdas) + " | " + ("; ".join(dict.fromkeys(motivos))[:220].replace("|", "¦") or "—") + " |")
    return "\n".join(L) + "\n"


def informe_comparacion(a: dict, b: dict, na: str, nb: str) -> str:
    L = ["# Comparación de tareas reales", ""]
    if a["tareas_sha"] != b["tareas_sha"]:
        return "\n".join(L + ["No son comparables: las tareas o sus comprobaciones han cambiado entre un resultado y otro."]) + "\n"
    if a["simulado"] or b["simulado"]:
        L += ["> Al menos uno es simulado: **no mide ningún modelo.**", ""]
    for k, texto in (("equipo", "equipo"), ("ollama", "versión de Ollama")):
        if a.get(k) != b.get(k):
            L += [f"> Distinto {texto}: los tiempos no son comparables.", ""]
    de_b = {v["nombre"]: v for v in b["variantes"]}
    parejas = [(v["nombre"], v["nombre"]) for v in a["variantes"] if v["nombre"] in de_b] or [(a["variantes"][0]["nombre"], b["variantes"][0]["nombre"])]
    for x, y in parejas:
        L += lineas_diferencia(f"{na} · {x}", f"{nb} · {y}", diferencia(_de(a, x), _de(b, y)))
    return "\n".join(L) + "\n"


# ── orden ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def estimar(tareas: list[dict], variantes: list[Variante], pasadas: int, tamanos: dict[str, int]) -> str:
    minutos = sum(HIPOTESIS_S[t["grupo"]] for t in tareas) / 60
    L = [f"{len(tareas)} tareas × {pasadas} pasadas × {len(variantes)} variante(s) = {len(tareas) * pasadas * len(variantes)} encargos.",
         f"Tiempo orientativo: unos {minutos * pasadas * len(variantes):.0f} min ({minutos:.0f} min por pasada y variante). Es una suposición hasta la primera pasada."]
    for v in variantes:
        t = tamanos.get(v.modelo)
        L.append(f"- {v.nombre}: {v.modelo}" + (f", {t / 2**30:.0f} GB de archivo; en memoria ocupa algo más" if t else " (Andromeda elige entre los instalados)" if v.modelo == AUTO else ""))
    return "\n".join(L + ["La GPU va a estar ocupada todo ese rato. No descarga nada ni sale a internet."])


def _app_abierta() -> int | None:
    for p in PUERTOS_APP:
        with contextlib.suppress(OSError):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{p}/api/health", timeout=1).read()  # nosec B310
            except urllib.error.HTTPError:
                pass
            return p
    return None


@contextlib.contextmanager
def _sin_reposo():
    """macOS: evita que el Mac se duerma a mitad (la pantalla sí puede apagarse). En Windows y Linux no se toca nada."""
    p = None
    if sys.platform == "darwin" and Path("/usr/bin/caffeinate").exists():
        p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])  # nosec B603
    try:
        yield
    finally:
        if p is not None:
            p.terminate()


@contextlib.contextmanager
def _cierre_limpio():
    """Cerrar la terminal o matar el proceso para igual que Ctrl+C: Andromeda no se queda arrancada por detrás."""
    antes = {x: signal.signal(x, signal.default_int_handler) for x in (signal.SIGTERM, getattr(signal, "SIGHUP", None)) if x}
    try:
        yield
    finally:
        for x, h in antes.items():
            signal.signal(x, h)


def _guardar(res: dict, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(destino)


def _commit(raiz: Path) -> str:
    if raiz == RAIZ and (sha := repo_sha()) != "sin-git":
        return sha
    v = raiz / "VERSION"
    return f"{raiz.name} ({v.read_text(encoding='utf-8').strip() if v.is_file() else '?'})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.tareas_reales", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelo", default="", help="uno o varios separados por comas; «auto» = lo elige Andromeda")
    ap.add_argument("--variante", action="append", default=[], help="«nombre [modelo=M] [app=CARPETA] [ANDROMEDA_X=valor]»; repetible, la primera es la referencia")
    ap.add_argument("--pasadas", type=int, default=3)
    ap.add_argument("--grupo", default="", help=f"solo estos grupos: {', '.join(GRUPOS)}")
    ap.add_argument("--solo", default="", help="solo estas tareas, por id")
    ap.add_argument("--estimar", action="store_true", help="dice qué haría y cuánto puede tardar, y sale")
    ap.add_argument("--simulado", action="store_true", help="sin modelo: reproduce soluciones escritas a mano")
    ap.add_argument("--ci", action="store_true", help="sale con 1 si alguna tarea falla")
    ap.add_argument("--continuar", type=Path, help="sigue un resultado que se cortó")
    ap.add_argument("--comparar", nargs=2, type=Path, metavar=("ANTES", "DESPUES"))
    ap.add_argument("--salida", type=Path, help="archivo JSON (por defecto, eval/results/tareas-reales-<fecha>.json)")
    ap.add_argument("--con-app-abierta", action="store_true", help="mide aunque Andromeda esté abierta (los tiempos no valdrán)")
    a = ap.parse_args(argv)

    if a.comparar:
        try:
            x, y = (json.loads(p.read_text(encoding="utf-8")) for p in a.comparar)
        except (OSError, ValueError) as exc:
            print(f"No se puede leer: {exc}", file=sys.stderr)
            return 2
        print(informe_comparacion(x, y, a.comparar[0].stem, a.comparar[1].stem))
        return 0

    tareas, sha = cargar()
    previo = None
    if a.continuar:
        try:
            previo = json.loads(a.continuar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"No se puede leer: {exc}", file=sys.stderr)
            return 2
        if previo["tareas_sha"] != sha:
            print("Las tareas han cambiado desde ese resultado: hay que empezar de nuevo.", file=sys.stderr)
            return 2
        tareas = [t for t in tareas if t["id"] in previo["ids"]]
        variantes = [Variante(v["nombre"], v["modelo"], v["app"], v["env"]) for v in previo["variantes"]]
        a.simulado, a.pasadas = previo["simulado"], previo["pasadas"]
    else:
        grupos, solo = {x for x in a.grupo.split(",") if x}, {x for x in a.solo.split(",") if x}
        raros = (grupos - set(GRUPOS)) | (solo - {t["id"] for t in tareas})
        if raros:
            print(f"No existe: {', '.join(sorted(raros))}", file=sys.stderr)
            return 2
        tareas = [t for t in tareas if (not grupos or t["grupo"] in grupos) and (not solo or t["id"] in solo)]
        modelos = ["fake:1b"] if a.simulado else [m.strip() for m in a.modelo.split(",") if m.strip()]
        if a.simulado and a.pasadas == ap.get_default("pasadas"):
            a.pasadas = 1
        try:
            variantes = leer_variantes(a.variante, modelos)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        if not variantes or not tareas or a.pasadas < 1:
            print("Falta --modelo (o --simulado).", file=sys.stderr)
            return 2

    ollama = version = None
    tamanos: dict[str, int] = {}
    if not a.simulado:
        ollama = h05.normalizar_host(os.environ.get("OLLAMA_HOST"))
        if not _ollama_vivo(ollama):
            print(f"Ollama no responde en {ollama}. Ábrelo y vuelve a intentarlo.", file=sys.stderr)
            return 3
        version = h05._http(ollama, "GET", "/api/version").get("version")
        tamanos = {m["name"]: m.get("size") or 0 for m in h05._http(ollama, "GET", "/api/tags").get("models", [])}
        faltan = sorted({v.modelo for v in variantes} - set(tamanos) - {AUTO})
        if faltan or not tamanos:
            print(f"No está instalado: {', '.join(faltan) or 'ningún modelo'}. Instalados: {', '.join(tamanos) or 'ninguno'}", file=sys.stderr)
            return 3
    print(estimar(tareas, variantes, a.pasadas, tamanos))
    if a.estimar:
        return 0
    if not a.simulado and not a.con_app_abierta and (p := _app_abierta()):
        print(f"Andromeda está abierta (puerto {p}). Ciérrala: usa el mismo modelo y falsearía los tiempos.", file=sys.stderr)
        return 2

    res = previo or {"version": 1, "fecha": time.strftime("%Y-%m-%d %H:%M"), "simulado": a.simulado, "tareas_sha": sha, "pasadas": a.pasadas,
                     "n_tareas": len(tareas), "ids": [t["id"] for t in tareas], "ollama": version, "equipo": h05.hardware_basico(),
                     "variantes": [{**asdict(v), "commit": _commit(v.raiz)} for v in variantes], "intentos": []}
    destino = a.continuar or a.salida or RESULTADOS / f"tareas-reales{'-sim' if a.simulado else ''}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    print(f"Resultado: {destino}\n", flush=True)
    parado = False
    try:
        with _sin_reposo(), _cierre_limpio():
            medir(res, tareas, variantes, ollama, lambda r: _guardar(r, destino), lambda s: print(s, flush=True))
    except TimeoutError as exc:
        print(f"Andromeda no arrancó: {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        parado = True
        print(f"\nParado. Para seguir: python -m eval.tareas_reales --continuar {destino}", file=sys.stderr)
    md = informe(res)
    destino.with_suffix(".md").write_text(md, encoding="utf-8")
    print("\n" + md)
    return 130 if parado else 1 if a.ci and not all(f["ok"] for f in res["intentos"]) else 0


if __name__ == "__main__":
    sys.exit(main())
