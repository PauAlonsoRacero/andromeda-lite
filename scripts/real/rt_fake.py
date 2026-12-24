"""Servidor falso un poco más listo para el kit de pruebas reales (hereda de tests/ad4_fake_backend.Fake; solo modo Ollama).

Añade: caché de prefijo REAL (prefijo común con la petición anterior del mismo modelo), duraciones en ns, elección de herramienta por
solapamiento de palabras, JSON desde un esquema (o eco de `DATOS_JSON: {...}`), etiquetas de un token. No sustituye a Ollama: solo
sirve para validar la tubería (ficheros, esquema, cálculo) sin modelo."""
from __future__ import annotations

import json
import re
import time

from tests.ad4_fake_backend import Fake

_W = re.compile(r"\w+", re.U)


def _words(t: str) -> list[str]:
    return t.split()


def _gen(schema, hint=None, depth=0):
    """Instancia mínima válida de un esquema JSON (con enums, anidados, arrays)."""
    if not isinstance(schema, dict):
        return None
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        props = schema.get("properties") or {}
        return {k: _gen(v, hint, depth + 1) for k, v in props.items() if k in (schema.get("required") or []) or depth < 2}
    if t == "array":
        n = max(1, int(schema.get("minItems") or 1))
        return [_gen(schema.get("items") or {}, hint, depth + 1) for _ in range(n)]
    if t == "integer":
        return int(schema["minimum"]) if "minimum" in schema else 1
    if t == "number":
        return float(schema["minimum"]) if "minimum" in schema else 1.5
    if t == "boolean":
        return True
    return "texto"


class _Shim:
    def __init__(self):
        self.out = None

    def _send(self, code, obj):
        self.out = (code, obj)


class SmartFake(Fake):
    def __init__(self, *a, **kw):
        kw.setdefault("declare", ("tools", "thinking"))
        self.notools = set(kw.pop("notools", ()))              # modelos que MIENTEN en /api/show: declaran tools pero Ollama responde 400 al usarlas
        super().__init__(*a, **kw)
        self._last: dict[str, list[str]] = {}

    def start(self):
        super().start()
        return self

    def _pick_tool(self, body, text):
        user = " ".join(str(m.get("content")) for m in body["messages"] if m.get("role") == "user").lower()
        uw = set(_W.findall(user))
        best, score = None, 0
        for t in body["tools"]:
            fn = t.get("function") or t
            nm = str(fn.get("name"))
            sc = 3 * sum(1 for p in nm.lower().split("_") if p and p in uw) + len(uw & set(_W.findall(str(fn.get("description", "")).lower())))
            if nm.lower() in user:
                sc += 10
            if sc > score:
                best, score = fn, sc
        if best is None or score < 2 or "no uses ninguna herramienta" in user or "sin herramientas" in user:
            return []
        quoted = re.findall(r'"([^"]+)"', str(body["messages"][-1].get("content")))
        nums = [int(x) for x in re.findall(r"\b\d+\b", str(body["messages"][-1].get("content")))]
        args = {}
        for k, sp in ((best.get("parameters") or {}).get("properties") or {}).items():
            ty = (sp or {}).get("type")
            if "enum" in (sp or {}):
                args[k] = sp["enum"][0]
            elif ty == "integer":
                args[k] = nums.pop(0) if nums else 1
            elif ty == "number":
                args[k] = float(nums.pop(0)) if nums else 1.0
            elif ty == "boolean":
                args[k] = True
            elif ty == "array":
                args[k] = []
            elif ty == "object":
                args[k] = _gen(sp)
            else:
                args[k] = quoted.pop(0) if quoted else "valor"
        req = (best.get("parameters") or {}).get("required") or []
        return [{"name": best.get("name"), "arguments": {k: v for k, v in args.items() if k in req or True}}]

    def chat(self, h, body):
        if body.get("tools") and str(body.get("model")) in self.notools:
            return h._send(400, {"error": f"registry.ollama.ai/library/{body.get('model')} does not support tools"})
        msgs = body.get("messages") or []
        text = "\n".join(str(m.get("content") or "") + json.dumps(m.get("tool_calls") or "") for m in msgs)
        words = _words(text)
        model = str(body.get("model"))
        prev = self._last.get(model, [])
        common = 0
        for a, b in zip(prev, words, strict=False):
            if a != b:
                break
            common += 1
        cached = common if self.cache else 0
        self._last[model] = words
        n_ctx = int((body.get("options") or {}).get("num_ctx") or self.show_ctx)
        ev_words = len(words) - cached
        content, thinking, calls, lps = None, "", [], None
        o_lps = body.get("logprobs")
        user_last = str(msgs[-1].get("content")) if msgs else ""
        m_lbl = re.search(r"Repite exactamente la etiqueta: (\S+)", user_last)
        if body.get("tools") and self.tools:
            calls = self._pick_tool(body, text)
            content = "" if calls else "No necesito herramientas."
        elif body.get("format") is not None and self.structured:
            m = re.search(r"DATOS_JSON: (\{.*\})", text)
            content = m.group(1) if m else json.dumps(_gen(body["format"]) if isinstance(body["format"], dict) else {"ok": True})
        elif m_lbl and o_lps:
            lab = m_lbl.group(1)
            tok = lab[0] if (lab.isdigit() and int(lab) >= 70) else lab
            content = tok
            lps = [{"token": tok, "logprob": -0.05, "top_logprobs": [{"token": tok, "logprob": -0.05}, {"token": "x", "logprob": -3.0}]}]
        elif (m := re.search(r"DATOS_JSON: (\{.*\})", text)):
            content = "```json\n" + m.group(1) + "\n```"
        if content is None:                                # resto: lógica del servidor falso del repo (sin herramientas ni formato)
            b2 = {k: v for k, v in body.items() if k not in ("tools", "format", "stream")}
            sh = _Shim()
            Fake.chat(self, sh, b2)
            d = (sh.out or (200, {}))[1]
            msg = d.get("message", {})
            content, thinking, lps = msg.get("content", ""), msg.get("thinking", ""), d.get("logprobs")
        if ev_words > n_ctx:                               # contexto desbordado: ollama recorta en silencio
            ev_words = n_ctx
        time.sleep(min(0.05, 0.0002 + ev_words * 0.000002))
        pec = max(1, int(ev_words * 1.3))
        durs = {"total_duration": int(2e6), "load_duration": 0 if prev else int(5e7), "prompt_eval_count": pec,
                "prompt_eval_duration": int(pec / 4000 * 1e9), "eval_count": max(1, len(content.split()) or 1), "eval_duration": int(2e7)}
        durs["eval_count"] = max(1, len((content or "").split()) + len(calls))
        msg = {"role": "assistant", "content": content or ""}
        if thinking:
            msg["thinking"] = thinking
        if calls:
            msg["tool_calls"] = [{"function": c} for c in calls]
        if body.get("stream"):
            h.send_response(200)
            h.send_header("Content-Type", "application/x-ndjson")
            h.end_headers()
            half = max(1, len(content) // 2)
            parts = [content[:half], content[half:]] if len(content) > 1 else [content]
            try:
                for p in parts:
                    h.wfile.write((json.dumps({"message": {"role": "assistant", "content": p}, "done": False}) + "\n").encode())
                    h.wfile.flush()
                    time.sleep(0.005)
                fin = {"message": {"role": "assistant", "content": "", **({"thinking": thinking} if thinking else {}),
                                   **({"tool_calls": msg.get("tool_calls")} if calls else {})}, "done": True, **durs}
                if lps:
                    fin["logprobs"] = lps
                h.wfile.write((json.dumps(fin) + "\n").encode())
            except (BrokenPipeError, ConnectionResetError):
                pass
            return None
        d = {"message": msg, "done": True, **durs}
        if lps is not None:
            d["logprobs"] = lps
        return h._send(200, d)
