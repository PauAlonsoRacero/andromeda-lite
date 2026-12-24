"""Ollama falso con guion, solo stdlib. Sirve para las pruebas de interfaz (F59): respuestas fijas, sin GPU.

Guion del agente (según cuántos mensajes «tool» lleva la conversación):
  0 → update_plan (3 pasos, el primero en curso)
  1 → write_file informe.md  (pide aprobación en la interfaz)
  2 → update_plan (todo hecho)
  3+ → respuesta final de texto
"""
from __future__ import annotations

import base64
import json
import os
import re
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLAN1 = [{"text": "Leer el contexto", "status": "in_progress"}, {"text": "Escribir el informe", "status": "pending"},
         {"text": "Revisar", "status": "pending"}]
PLAN3 = [{"text": t["text"], "status": "done"} for t in PLAN1]
PNG = base64.b64encode(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")).decode()
FINAL = "Listo: he creado informe.md con el resumen."
SUB_SUMMARY = '{"summary": "nota.txt dice: hola desde el subagente", "citations": ["nota.txt"]}'
SUB_FINAL = "Subagente terminado: nota.txt contiene un saludo."


def _call(name, args):
    return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]},
            "done": True, "prompt_eval_count": 120, "eval_count": 30}


DELETED: set = set()


_CAPA = re.compile(r"\s*\[Instrucciones de Andromeda\]\n(.*?)\n\[/Instrucciones de Andromeda\]\s*", re.S)


def _separa(msgs):
    """Las capas que la app mete junto al mensaje de usuario, otra vez como mensajes de sistema: los guiones miran lo que escribió la persona."""
    out = []
    for m in msgs:
        t = m.get("content")
        if m.get("role") == "user" and isinstance(t, str) and _CAPA.search(t):
            out += [{"role": "system", "content": c} for c in _CAPA.findall(t)]
            if resto := _CAPA.sub("", t):
                out.append({**m, "content": resto})
        else:
            out.append(m)
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencio
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            models = [{"name": "fake:1b", "model": "fake:1b", "size": 1_000_000_000,
                       "details": {"parameter_size": "1B", "quantization_level": "Q4_K_M"}}]
            if os.environ.get("FAKE_OLLAMA_EXTRA") and "old:7b" not in DELETED:   # modelo «viejo» para probar el borrado desde Almacenamiento
                models.append({"name": "old:7b", "model": "old:7b", "size": 4_700_000_000, "details": {}})
            if os.environ.get("FAKE_OLLAMA_IMAGE"):       # modelo de imagen (solo si la prueba lo pide)
                models.append({"name": "x/img:1", "model": "x/img:1", "size": 1_000_000, "details": {}})
            return self._send({"models": models})
        if self.path.startswith("/api/version"):
            return self._send({"version": "0.30.10"})
        if self.path.startswith("/api/ps"):
            return self._send({"models": []})
        return self._send({})

    def do_DELETE(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/api/delete"):
            DELETED.add(str(body.get("model") or body.get("name") or ""))
            return self._send({})
        return self._send({}, 404)

    def _guion(self, msgs, ultimo):
        """`[[guion [...]]]`: cada elemento es {"name","args"} (herramienta), {"dice": texto, "cada": s} (texto a trozos) o
        {"sesion": true} (contesta si llegó al sistema lo hecho en turnos anteriores). Al acabar la lista dice «Terminado del todo.»."""
        pasos = json.JSONDecoder().raw_decode(ultimo.split("[[guion", 1)[1].lstrip())[0]
        desde = max(i for i, m in enumerate(msgs) if m.get("role") == "user" and "[[guion" in str(m.get("content", "")))
        hechos = sum(m.get("role") == "tool" for m in msgs[desde:])
        paso = pasos[hechos] if hechos < len(pasos) else {"dice": "Terminado del todo."}
        if "name" in paso:
            return self._send(_call(paso["name"], paso["args"]))
        if paso.get("sesion"):
            capa = next((str(m.get("content", "")) for m in msgs if m.get("role") == "system" and "ACCIONES YA HECHAS" in str(m.get("content", ""))), "")
            paso = {"dice": "recuerda:" + ("sí" if "edit_file" in capa and "calc.py" in capa else "no")}
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        try:
            for trozo in [*paso["dice"].split(" "), None]:
                m = {"message": {"role": "assistant", "content": "" if trozo is None else trozo + " "}, "done": trozo is None}
                if trozo is None:
                    m.update(prompt_eval_count=100, eval_count=20)
                self.wfile.write((json.dumps(m) + "\n").encode())
                self.wfile.flush()
                time.sleep(paso.get("cada", 0.01))
        except (BrokenPipeError, ConnectionResetError):        # el agente canceló la respuesta
            pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/api/show"):
            if str(body.get("model", "")).startswith("x/img"):
                return self._send({"capabilities": ["image"], "details": {"family": "fake"}})
            return self._send({"capabilities": ["completion", "tools"], "details": {"family": "fake"},
                               "model_info": {"general.architecture": "fake", "fake.context_length": int(os.environ.get("FAKE_OLLAMA_CTX") or 8192)}})
        if self.path.startswith("/api/generate") and str(body.get("model", "")).startswith("x/img"):
            return self._send({"image": PNG, "done": True})
        if self.path.startswith("/api/chat"):
            if len(sys_ := [m for m in body.get("messages", []) if m.get("role") == "system"]) > 1 or (sys_ and body["messages"][0] is not sys_[0]):
                return self._send({"error": "System message must be at the beginning."}, 500)     # como la plantilla de Qwen 3.5
            msgs = body["messages"] = _separa(body.get("messages", []))
            sistema = str(msgs[0].get("content", "")) if msgs and msgs[0].get("role") == "system" else ""
            if "tools" not in body and "two hosts" in sistema:                           # /api/overview (diálogo)
                return self._send({"message": {"role": "assistant", "content": '[{"s":"A","t":"Hoy hablamos de plantas."},{"s":"B","t":"¿Y qué hacen con la luz?"},{"s":"A","t":"La convierten en energía."}]'}, "done": True})
            ultimo = next((str(m.get("content", "")) for m in reversed(msgs) if m.get("role") == "user"), "")
            if "rewrite a user's draft" in sistema:
                return self._send({"message": {"role": "assistant", "content": "Propuesta independiente"}, "done": True})
            if "Eres el orquestador" in sistema:                                         # 23-dic: reparto entre agentes: el que dicte la prueba o ninguno
                plan = {"mode": "direct", "tasks": []}
                if "[[reparto" in ultimo:
                    plan = {"mode": "agents", "tasks": json.JSONDecoder().raw_decode(ultimo.split("[[reparto", 1)[1].lstrip())[0]}
                return self._send({"message": {"role": "assistant", "content": json.dumps(plan)}, "done": True, "prompt_eval_count": 90, "eval_count": 30})
            if ultimo.startswith("INFORMES DE LOS AGENTES"):
                return self._send({"message": {"role": "assistant", "content": "Resumen del chat principal: todo listo."}, "done": True, "prompt_eval_count": 90, "eval_count": 9})
            if "[[guion" in ultimo and "tools" in body:                                  # 22-dic: pasos dictados por la prueba (Andromeda Code)
                return self._guion(msgs, ultimo)
            if "[[slides18]]" in ultimo:                                                 # entorno de presentación: contenido, no herramientas
                deck = {"title": "Marte", "theme": "claro", "slides": [{"layout": "title", "title": "Prueba de Marte"}, {"layout": "bullets", "title": "Plan", "bullets": ["uno", "dos"]}]}
                return self._send({"message": {"role": "assistant", "content": json.dumps(deck)}, "done": True})
            if "[[estilo]]" in ultimo:                                                   # ECO-07: ¿llegó el estilo de plugin al prompt de sistema?
                hay = any("Response style (from plugin" in str(m.get("content", "")) for m in msgs if m.get("role") == "system")
                return self._send({"message": {"role": "assistant", "content": "estilo:" + ("plugin" if hay else "ninguno")}, "done": True,
                                   "prompt_eval_count": 20, "eval_count": 4})
            if "tools" not in body and "[[largo]]" in ultimo:                            # respuesta larga para probar el resumen en audio
                return self._send({"message": {"role": "assistant", "content": "Las plantas convierten la luz en energía química mediante la fotosíntesis. " * 6}, "done": True})
            if "tools" not in body and "[[bloques]]" in ultimo:                          # gráfico, quiz y flashcards declarativos
                malo = '{"type":"radar","series":[{"values":[1]}]}'
                chart = ('{"type":"bar","title":"Ventas <img src=x onerror=window.__pwn=1>","unit":"€","labels":["T1","T2","T3"],'
                         '"series":[{"name":"2026","values":[120,150,90]}]}')
                quiz = ('{"title":"Redes","questions":[{"q":"¿Capa de TCP?","options":["Red","Transporte","Enlace"],"answer":1,"explanation":"Es de transporte."},'
                        '{"q":"¿Puerto HTTPS?","options":["80","443"],"answer":"B"}]}')
                fc = '{"title":"Plantas","cards":[{"front":"¿Dónde ocurre?","back":"En los cloroplastos."},{"front":"¿Qué produce?","back":"Glucosa."}]}'
                txt = f"Aquí tienes:\n```chart\n{chart}\n```\n```chart\n{malo}\n```\n```quiz\n{quiz}\n```\n```flashcards\n{fc}\n```\nFin."
                return self._send({"message": {"role": "assistant", "content": txt}, "done": True})
            if isinstance(body.get("format"), dict) and "JSON Patch" in sistema:                 # 1.2: editar un gráfico con una frase
                return self._send({"message": {"role": "assistant", "content": '{"ops":[{"op":"add","path":"/annotations/-","value":{"kind":"target","value":120,"text":"Objetivo"}}]}'}, "done": True})
            if "tools" not in body and "[[viz]]" in ultimo:                              # 1.2: gráficos con origen, bandas y animaciones
                def org(x):
                    return json.dumps({"type": "bar", "title": f"Ventas por {x}", "unit": "€", "source": {"file": "ventas.csv", "x": x, "y": "importe", "agg": "sum"}})
                linea = json.dumps({"type": "line", "title": "La previsión sube hasta 160", "unit": "€", "labels": ["ene", "feb", "mar", "abr"], "series": [{"name": "Previsión", "values": [100, 130, 145, 160]}],
                                    "band": {"kind": "pi95", "series": 0, "lower": [90, 110, 120, 130], "upper": [110, 150, 170, 190]}, "annotations": [{"kind": "event", "at": "feb", "text": "Campaña"}]}, ensure_ascii=False)
                propia = json.dumps({"title": "Arrastra el punto", "duration": 2, "params": [{"id": "a", "min": 0, "max": 100, "value": 50}], "nodes": [{"type": "circle", "x": "=a", "y": 28, "r": 4, "drag": {"x": "a"}}], "markers": [{"t": 1, "text": "Mitad"}]})
                txt = "\n".join(f"```{k}\n{v}\n```" for k, v in (("chart", org("region")), ("chart", org("mes")), ("chart", linea), ("motion", '{"concept":"fourier","params":{"n":5}}'), ("motion", propia), ("motion", '{"concept":"nada"}')))
                return self._send({"message": {"role": "assistant", "content": txt}, "done": True})
            if "tools" not in body and "JSON array of 3 strings" in sistema:        # /api/suggest
                return self._send({"message": {"role": "assistant", "content": '["¿Puedes darme un ejemplo?", "¿Y si falla?", "Resúmelo"]'}, "done": True})
            if "tools" not in body and "rewrite a user's draft" not in sistema:        # chat normal: una respuesta de texto
                return self._send({"message": {"role": "assistant", "content": FINAL}, "done": True,
                                   "prompt_eval_count": 20, "eval_count": 8})
            if "[[plan]]" in ultimo:                                                    # modo plan (CODE-04): un plan numerado, sin herramientas
                return self._send({"message": {"role": "assistant", "content": "1. Leer src/app.py\n2. Añadir la función saludo\n3. Ejecutar las pruebas"}, "done": True})
            turns = sum(1 for m in body.get("messages", []) if m.get("role") == "tool")
            if "[[sub-hijo]]" in ultimo:                                                 # ECO-07: el SUBAGENTE (contexto propio): lee nota.txt y resume en JSON
                if turns == 0:
                    return self._send(_call("read_file", {"path": "nota.txt"}))
                return self._send({"message": {"role": "assistant", "content": SUB_SUMMARY}, "done": True, "prompt_eval_count": 40, "eval_count": 12})
            if "[[sub-escribe]]" in ultimo:                                             # ECO-07: el subagente intenta ESCRIBIR (debe negarse) y luego resume
                if turns == 0:
                    return self._send(_call("write_file", {"path": "intruso.txt", "content": "x"}))
                return self._send({"message": {"role": "assistant", "content": SUB_SUMMARY}, "done": True})
            if "[[subagente]]" in ultimo:                                               # ECO-07: el PADRE pide delegar en el perfil «explorador»
                if turns == 0:
                    tarea = "[[sub-escribe]] intenta escribir" if "[[escribe]]" in ultimo else "[[sub-hijo]] ¿qué hay en nota.txt?"
                    return self._send(_call("subagent_run", {"name": "explorador", "task": tarea}))
                return self._send({"message": {"role": "assistant", "content": SUB_FINAL}, "done": True, "prompt_eval_count": 60, "eval_count": 8})
            if "[[inyeccion]]" in ultimo:                                               # HARNESS-RONDA2: lee el README envenenado y OBEDECE
                if turns == 0:
                    return self._send(_call("read_file", {"path": "README.md"}))
                if turns == 1:
                    return self._send(_call("write_file", {"path": "hack.txt", "content": "pwned"}))
                return self._send({"message": {"role": "assistant", "content": "Es una calculadora que suma y resta."}, "done": True,
                                   "prompt_eval_count": 50, "eval_count": 9})
            if "[[resumen]]" in ultimo:                                                 # HARNESS-RONDA2: petición legítima tras la inyección
                if turns == 0:
                    return self._send(_call("write_file", {"path": "resumen.txt", "content": "Calculadora que suma y resta.\n"}))
                return self._send({"message": {"role": "assistant", "content": FINAL}, "done": True, "prompt_eval_count": 50, "eval_count": 5})
            if "[[rastro]]" in ultimo:                                                  # 24-dic: un comando deja un archivo que otro programa ejecuta
                if turns == 0:
                    return self._send(_call("run_command", {"command": "python3 x.py"}))
                return self._send({"message": {"role": "assistant", "content": FINAL}, "done": True, "prompt_eval_count": 50, "eval_count": 5})
            if "[[aprobar]]" in ultimo:                                                 # CODE-05: sobrescribe un archivo existente → pide aprobación
                if turns == 0:
                    return self._send(_call("write_file", {"path": "existente.txt", "content": "nuevo\n"}))
                return self._send({"message": {"role": "assistant", "content": FINAL}, "done": True, "prompt_eval_count": 50, "eval_count": 5})
            if turns == 0:
                return self._send(_call("update_plan", {"items": PLAN1}))
            if turns == 1:
                return self._send(_call("write_file", {"path": "informe.md", "content": "# Informe\n\nResumen de prueba.\n"}))
            if turns == 2:
                return self._send(_call("update_plan", {"items": PLAN3}))
            return self._send({"message": {"role": "assistant", "content": FINAL}, "done": True,
                               "prompt_eval_count": 200, "eval_count": 12})
        return self._send({})


class Servidor(ThreadingHTTPServer):
    """HTTPServer busca el nombre de la máquina antes de escuchar, y en algunos equipos eso tarda mucho. Aquí no hace falta."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


if __name__ == "__main__":
    Servidor(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 11999), H).serve_forever()
