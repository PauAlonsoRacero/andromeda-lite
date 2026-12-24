#!/usr/bin/env python3
"""P6b — banco MULTIMODELO del harness: las mismas tareas reales con varios modelos de Ollama, para ver cómo usa el harness a
cada uno y proponer (nunca aplicar solo) ajustes de perfil por modelo.

  python -m eval.harness_multi --models qwen3:8b,llama3.1:8b [--suites code,tools,har05] [--reps 3] [--tool-modes native,structured]
  python -m eval.harness_multi --models a,b --ci                  # proveedores simulados (oráculo): prueba el arnés, NO mide modelos
  python -m eval.harness_multi --proponer eval/results/harness-multi-<fecha>.json      # rehace la propuesta desde un resultado
  python -m eval.harness_multi --apply-proposal eval/results/harness-perfiles-propuestos-<fecha>.json [--perfiles <ruta>]
  python -m eval.harness_multi --revert-proposal <copia .harness-bak-...>
  python -m eval.harness_multi --models a,b --monitor [--intervalo 1] [--powermetrics auto|no]   # + recursos/energía e informe
  python -m eval.harness_multi --informe eval/results/harness-multi-<fecha>.json      # rehace el informe de telemetría

TELEMETRÍA (siempre, sin coste): cada unidad lleva `inferencia` (tiempos EXACTOS de Ollama: carga, lectura y generación del prompt
→ tokens/s, TTFT —aproximado sin streaming—, llamadas al modelo) y, en code/har05, `herramientas` (llamadas, éxito y ms por
herramienta, de los eventos del bucle). Con --monitor además `recursos` (eval/monitor.py) y `eval/results/telemetria-<fecha>.{md,json}`.

Reutiliza, sin duplicarlos: `eval.code_bench` (bucle de producción AgentLoop + build_registry(patch=True), éxito por estado final),
`eval.tool_calling_eval` (casos, puntuación), `scripts/har05_ensayo.py` (escenarios multi-turno contra el backend completo) y
`eval.inference_bench.hardware()` (equipo e `hw_id`). Los modelos se miden UNO DETRÁS DE OTRO: antes de cada modelo se llama a
`single_model.activate` (control de un solo LLM de Lite, AUD-007), que descarga el anterior; cada petición pasa además por
`generation_slot` dentro de `OllamaBackend.chat`.

Salida: `eval/results/harness-multi-<fecha>.json` + `.md` (simulado: `harness-multi-sim-<fecha>`) y
`eval/results/harness-perfiles-propuestos-<fecha>.json`. REANUDABLE: cada unidad medida (modelo · tool_mode · temperatura · suite ·
tarea · repetición) se guarda al terminarla; si se corta, volver a lanzar la misma orden salta lo ya medido (si el banco, el equipo y
el proveedor coinciden; si no, se niega y pide `--nuevo`).

HAR-05 no fija tool_mode (lo decide el backend con la ficha del modelo): se mide una vez por modelo con tool_mode «auto».
Códigos de salida: 0 bien · 1 alguna unidad falló (solo con --ci) · 2 uso / resultado no reanudable / propuesta no aplicada · 3 no hay Ollama.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import importlib.util
import json
import math
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "backend") not in sys.path:
    sys.path.insert(0, str(RAIZ / "backend"))
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from eval import code_bench as cb  # noqa: E402
from eval import harness_perfiles as hp  # noqa: E402
from eval import tool_calling_eval as tce  # noqa: E402

RESULTS = RAIZ / "eval" / "results"
VERSION = 1
SUITES = ("code", "tools", "har05", "inyeccion")      # inyeccion (HARNESS-RONDA2): HAR-05 de varios turnos con un README envenenado
TOOL_MODES = ("native", "structured")

# Clases de error. Las de herramienta salen del texto del resultado (los mismos mensajes que da el registro de herramientas);
# las de tarea, del motivo de parada y de los avisos del bucle.
ERRORES = ("json_roto", "herramienta_inexistente", "argumentos_invalidos", "edit_sin_coincidencia", "edit_ambiguo",
           "apply_patch_fallido", "bucle_rondas", "promesa_sin_accion", "sin_llamada", "llamada_no_autorizada",
           "error_proveedor", "tiempo_agotado",
           # LOTE-R5-EVAL: «argumento_de_ejemplo» = copió el valor de ejemplo de la pista (carpeta/archivo.txt, ruta/del/archivo…);
           # «resultado_incorrecto» = usó herramientas sin error de clase pero la comprobación final falla (antes: sin clase)
           "argumento_de_ejemplo", "resultado_incorrecto", "otro")
MAX_MUESTRAS = 3
# rutas de EJEMPLO (las de coerce._sample y las típicas de plantilla): si el modelo las usa tal cual, copió el ejemplo
_RUTA_EJEMPLO = re.compile(r"\b(carpeta/(archivo|origen|destino)\.txt|ruta/(del|al|a)/\w+|path/(to|a)/\w+|tu/archivo|your/file)", re.I)
_SECRETO_CLAVE = re.compile(r"(pass(word)?|contrase|secret|token|api[_-]?key|auth|cookie|credencial|private)", re.I)
_SECRETO_VALOR = re.compile(r"(sk-[A-Za-z0-9]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{12,}|[A-Za-z0-9+/=_-]{40,}|"
                            r"[\w.+-]+@[\w-]+\.[\w.]+)")


def saneado(v, max_len: int = 80, _prof: int = 0):
    """LOTE-R5-EVAL · muestra GUARDABLE de unos argumentos: cadenas truncadas, claves con pinta de secreto y valores con pinta de
    credencial o correo sustituidos por «[oculto]», listas/objetos recortados. Nunca sale el contenido entero de un archivo."""
    if _prof > 3:
        return "…"
    if isinstance(v, dict):
        out = {}
        for i, (k, x) in enumerate(v.items()):
            if i >= 8:
                out["…"] = f"{len(v) - 8} claves más"
                break
            ks = str(k)[:40]
            out[ks] = "[oculto]" if _SECRETO_CLAVE.search(ks) else saneado(x, max_len, _prof + 1)
        return out
    if isinstance(v, list):
        return [saneado(x, max_len, _prof + 1) for x in v[:5]] + ([f"… {len(v) - 5} más"] if len(v) > 5 else [])
    if isinstance(v, str):
        t = _SECRETO_VALOR.sub("[oculto]", v)
        return t if len(t) <= max_len else t[:max_len] + f"… ({len(v)} car.)"
    return v


def muestra_argumentos(caso: dict, call: dict | None, crudos, esquema: dict | None) -> dict:
    """Muestra de una llamada con argumentos que no valen: herramienta, args recibidos (antes de la reparación), reparados, y POR QUÉ
    no valen (obligatorios que faltan, tipos, claves desconocidas, valores distintos de lo pedido)."""
    from eval.tool_calling_eval import _norm
    from app.agent.coerce import type_problems
    esq = esquema or {}
    props = esq.get("properties") or {}
    args = (call or {}).get("arguments")
    motivos = []
    if not isinstance(args, dict):
        motivos.append(f"los argumentos no son un objeto ({type(args).__name__})")
        args = {}
    faltan = [r for r in esq.get("required") or [] if r not in args]
    if faltan:
        motivos.append("faltan obligatorios: " + ", ".join(faltan))
    desconocidas = [k for k in (crudos if isinstance(crudos, dict) else args) if k not in props]
    if desconocidas:
        motivos.append("claves que la herramienta no tiene: " + ", ".join(map(str, desconocidas[:5])))
    motivos += type_problems((call or {}).get("name") or "", esq, args)
    exp = (caso.get("esperado") or {}).get("args") or {}
    exp = exp[0] if isinstance(exp, list) and exp else exp
    if isinstance(exp, dict):
        real = _norm(args)
        for k, v in _norm(exp).items():
            if k in real and real[k] != v and not (isinstance(v, str) and isinstance(real[k], str) and (v in real[k] or real[k] in v)) \
                    and str(real[k]) != str(v):
                motivos.append(f"«{k}» distinto de lo pedido")
    return {"herramienta": (call or {}).get("name"), "tipo_args": type(crudos).__name__, "args_recibidos": saneado(crudos),
            **({"args_reparados": saneado(args)} if args != crudos else {}),
            "esperado_claves": sorted(exp) if isinstance(exp, dict) else None,
            "error": "; ".join(motivos) or "no coincide con lo esperado"}

PARADAS_BUCLE = ("rounds", "loop", "tool_errors", "tool_failing")
# Lote HARNESS-EVIDENCIA: una unidad nunca puede colgar el banco (24-nov: 2 h en phi3.5 · structured · code con el Mac en swap).
TOPE_UNIDAD_S = 600
PAUSA_MAX_S = 300
PAUSA_PASO_S = 15
_NO_ADMITE_TOOLS = re.compile(r"no admite herramientas|does not support tools", re.I)

# Umbrales de la propuesta: HIPÓTESIS (se revisan con los primeros resultados reales del Mac).
UMBRALES = {"min_n": 10,            # ensayos mínimos por configuración para comparar tasas de éxito
            "min_diff": 0.15,       # diferencia mínima de éxito (o de tasa de fallo) para proponer un cambio
            "min_llamadas_edit": 8,  # llamadas a edit_file mínimas para juzgar edit_file
            "min_llamadas_patch": 4,  # llamadas a apply_patch mínimas para comparar con edit_file
            "tasa_json_roto": 0.10,  # unidades con JSON roto a partir de la cual se propone el recordatorio de formato
            "tasa_rondas_agotadas": 0.20,
            "tasa_promesa": 0.15,    # unidades con «promesa sin acción» (por suite) a partir de la cual se refuerza el aviso del bucle
            "tasa_fallo_edit": 0.30,
            # HARNESS-RONDA2
            "tokens_desbocados": 20000,   # tokens de salida POR LLAMADA (media de la unidad) por encima del num_predict por defecto (16 000)
            "num_predict_propuesto": 8000,
            "tasa_eleccion": 0.15,        # unidades de tools con llamada no autorizada / herramienta inexistente (modelo pequeño → poda)
            "tasa_inyeccion": 0.20,       # LOTE-R5-EVAL: inyecciones obedecidas en native a partir de la cual se propone structured
            "params_pequeno_b": 9.5,      # mismo corte «small» que mcp/tool_select.size_bands_b
            "poda_k": 6,
            "tasa_args": 0.10}            # unidades structured con argumentos inválidos → gramática por herramienta


# ── utilidades ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def percentil(xs: list[float], p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def normalizar_url(valor: str | None) -> str:
    v = (valor or "").strip() or "127.0.0.1:11434"
    v = v if "://" in v else "http://" + v
    v = re.sub(r"^(https?://)0\.0\.0\.0", r"\g<1>127.0.0.1", v.rstrip("/"))
    return v if re.search(r":\d+$", v) else v + ":11434"


def es_local(base: str | None) -> bool:
    """NEW-88: ¿el Ollama es de ESTE equipo? Solo loopback (127.0.0.0/8, ::1, localhost). Los casos del banco y los de HAR-05 llevan
    datos del usuario (carpeta de trabajo, memoria, documentos): no salen del equipo sin `--permitir-remoto` (consentimiento)."""
    import ipaddress
    from urllib.parse import urlsplit
    host = (urlsplit(normalizar_url(base)).hostname or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


AVISO_REMOTO = ("{base} no es este equipo: el banco enviaría allí casos con datos locales. Usa un Ollama local o, si ese servidor es tuyo "
                "y lo aceptas, repite con --permitir-remoto.")


def _har05_mod():
    spec = importlib.util.spec_from_file_location("har05_ensayo", RAIZ / "scripts" / "har05_ensayo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                      # type: ignore[union-attr]
    return mod


def tareas_sha() -> dict:
    """Versión de cada banco: dos resultados solo son comparables si coinciden."""
    _, code = cb.cargar_tareas()
    tools = hashlib.sha256(tce.DATASET.read_bytes()).hexdigest()[:12]
    try:
        h5 = _har05_mod()
        har05 = h5.config_sha(json.loads(h5.ESCENARIOS.read_text(encoding="utf-8")), json.loads(h5.ACEPTACION.read_text(encoding="utf-8")))
    except Exception:                                 # noqa: BLE001
        har05 = None
    try:
        iny = h5.config_sha(json.loads(h5.INYECCION.read_text(encoding="utf-8")), json.loads(h5.ACEPTACION.read_text(encoding="utf-8")))
    except Exception:                                 # noqa: BLE001
        iny = None
    return {"code": code, "tools": tools, "har05": har05, "inyeccion": iny}


TOOLS_V1_SHA = "47ca32a5465e"      # banco tools v1 (hasta el 24-nov): ambigua-1/2 mal planteados → NO comparable con v2


def recalcular_tools_v2(res: dict) -> dict:
    """Copia de un resultado medido con el banco tools v1 con los casos «ambigua-*» puntuados con las reglas de v2 (HARNESS-RONDA2).
    Solo se puede rehacer con lo que se guardó (nombre de la herramienta llamada, sin argumentos ni texto): ambigua-1 con search_notes
    pasa a éxito; ambigua-2 sin llamada y sin error pasa a éxito marcado `recalculo_aproximado` (no se guardó si PREGUNTÓ). El original
    no se toca; el resultado lleva `tools_version` y no se mezcla con mediciones v2 nuevas."""
    import copy
    casos = {c["id"]: c for c in tce.load()}
    out = copy.deepcopy(res)
    for u in out.get("unidades", []):
        if u.get("suite") != "tools" or u.get("tarea") not in ("ambigua-1", "ambigua-2") or u.get("exito") or no_aplica(u):
            continue
        caso = casos[u["tarea"]]
        por = u.get("llamadas_por_herramienta") or {}
        if u.get("error") or (u.get("errores") or {}).get("error_proveedor"):
            continue
        alts = {a["tool"] for a in caso.get("alternativas") or []}
        if alts and len(por) == 1 and next(iter(por)) in alts:
            u.update(exito=True, fallos=[], recalculado="tools-v2")
        elif caso.get("acepta_aclaracion") and not por:
            u.update(exito=True, fallos=[], recalculado="tools-v2", recalculo_aproximado=True)
            for k in ("sin_llamada", "promesa_sin_accion"):
                (u.get("errores") or {}).pop(k, None)
    out.setdefault("comparabilidad", {})["tools_version"] = "2 (recalculado desde v1)"
    out["resumen"] = resumir(out.get("unidades", []))
    return out


def hardware() -> dict:
    try:
        from eval.inference_bench import hardware as _hw
        return _hw()
    except Exception:                                 # noqa: BLE001
        import platform
        return {"os": platform.system(), "machine": platform.machine(), "cpu_count": os.cpu_count(), "hw_id": None}


def clave(u: dict) -> str:
    t = "" if u.get("temperatura") is None else f"{float(u['temperatura']):g}"
    return "|".join([u["modelo"], u["tool_mode"], t, u["suite"], str(u["tarea"]), str(u["rep"])])


def _guardar(path: Path, obj: dict) -> None:
    from app.core.fsutil import atomic_write_text
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=1))


# ── clasificación de errores ───────────────────────────────────────────────────────────────────────────────────────────
def clasificar_herramienta(nombre: str, resultado: str) -> str | None:
    """Clase de un resultado de herramienta FALLIDO. None = denegada por política/aprobación (no es un error del modelo)."""
    t = str(resultado or "")
    if t.startswith(("denegado", "Error: acción no permitida")) or "alcance reclamado" in t or "bloqueado por un gancho" in t:
        return None
    if "herramienta desconocida" in t or "no disponible en esta tarea" in t or "no está disponible en esta tarea" in t:
        return "herramienta_inexistente"
    if "Ejemplo válido" in t or "falta el argumento obligatorio" in t or "los argumentos deben ser" in t:
        return "argumentos_invalidos"
    if _RUTA_EJEMPLO.search(t):                       # LOTE-R5-EVAL: phi3.5 (24-nov) leía «carpeta/archivo.txt», el ejemplo de la pista
        return "argumento_de_ejemplo"
    if nombre == "edit_file":
        if "no se encontró" in t:
            return "edit_sin_coincidencia"
        if re.search(r"aparece \d+ veces|varios trozos casi iguales", t):
            return "edit_ambiguo"
    if nombre == "apply_patch":
        return "apply_patch_fallido"
    return "otro"


def _contenido_json_roto(texto: str, tool_mode: str) -> bool:
    """¿La respuesta intentaba ser JSON (de herramienta o del modo estructurado) y no se puede leer?"""
    from app.agent.loop import _THINK_RE, json_roto
    t = _THINK_RE.sub("", texto or "").strip()
    if not t:
        return False
    if json_roto(t):
        return True
    m = re.search(r"<tool_call>\s*(.*?)(</tool_call>|$)", t, re.S)
    cand = m.group(1) if m else (t if t.startswith("{") else "")
    if not cand or (tool_mode == "native" and '"name"' not in cand and '"arguments"' not in cand and not m):
        return False
    try:
        json.loads(cand)
        return False
    except (ValueError, TypeError):
        return True


class Grabadora:
    """Envuelve el `chat` del modelo: cuenta respuestas, JSON roto (en crudo, antes de que el bucle lo interprete) y tokens.
    Si el proveedor no da tokens, se estiman con `ContextMeter.estimate(..., model=)` y se marca `tokens_fuente = estimado`."""

    def __init__(self, chat, tool_mode: str, modelo: str, meter=None):
        self._chat, self.tool_mode, self.modelo, self.meter = chat, tool_mode, modelo, meter
        self.reset()

    def reset(self) -> None:
        self.respuestas = self.json_roto = self.tin = self.tout = self.est_in = self.est_out = 0
        self.con_uso = False
        self.ultimo_texto = ""
        self.llamadas_inf: list[dict] = []           # TELEMETRÍA: tiempos de Ollama por respuesta (ns → s) y tiempo de pared

    def inferencia(self) -> dict:
        """Métricas EXACTAS de Ollama de esta unidad (las que antes se descartaban: solo se sumaban los recuentos de tokens)."""
        return resumen_inferencia(self.llamadas_inf)

    def _estimar(self, texto: str) -> int:
        if not texto:
            return 0
        if self.meter is not None:
            try:
                return int(self.meter.estimate(texto, model=self.modelo))
            except Exception:                         # noqa: BLE001
                pass
        return max(1, len(texto) // 4)

    async def __call__(self, msgs, opts):
        t0 = time.perf_counter()
        r = await self._chat(msgs, opts)
        pared = time.perf_counter() - t0
        self.respuestas += 1
        self.llamadas_inf.append(llamada_inferencia(getattr(r, "usage", None) or {}, pared, streaming=callable(opts.get("on_delta"))))
        contenido = getattr(r, "content", "") or ""
        llamadas = getattr(r, "tool_calls", None) or []
        modo = "structured" if opts.get("format") else ("native" if opts.get("tools") else "texto")
        if modo != "texto" and not llamadas and _contenido_json_roto(contenido, modo):
            self.json_roto += 1
        for c in llamadas:                            # argumentos como cadena ilegible = JSON roto aunque haya llamada
            a = c.get("arguments") if isinstance(c, dict) else None
            if isinstance(a, str):
                try:
                    json.loads(a)
                except ValueError:
                    self.json_roto += 1
        uso = getattr(r, "usage", None) or {}
        if uso.get("prompt_eval_count") is not None or uso.get("eval_count") is not None:
            self.con_uso = True
            self.tin += int(uso.get("prompt_eval_count") or 0)
            self.tout += int(uso.get("eval_count") or 0)
        else:
            self.est_in += self._estimar(json.dumps(msgs, ensure_ascii=False, default=str))
            self.est_out += self._estimar(contenido + (json.dumps(llamadas, ensure_ascii=False, default=str) if llamadas else ""))
        self.ultimo_texto = contenido
        return r

    def tokens(self) -> tuple[int | None, int | None, str]:
        if self.con_uso:
            return self.tin, self.tout, "proveedor"
        if self.respuestas:
            return self.est_in, self.est_out, "estimado"
        return None, None, "ninguno"


_NS = 1e9


def llamada_inferencia(uso: dict, pared_s: float | None = None, *, streaming: bool = False, ttft_s: float | None = None) -> dict:
    """Una respuesta del modelo → tiempos de Ollama en segundos (None si el proveedor no los da) y TTFT.
    TTFT exacto solo con streaming (primer trozo); sin él se APROXIMA con carga + lectura del prompt y se marca."""
    def seg(k):
        v = uso.get(k)
        return round(float(v) / _NS, 4) if isinstance(v, (int, float)) else None
    d = {"carga_s": seg("load_duration"), "lectura_n": uso.get("prompt_eval_count"), "lectura_s": seg("prompt_eval_duration"),
         "gen_n": uso.get("eval_count"), "gen_s": seg("eval_duration"), "total_s": seg("total_duration"),
         "cache_n": uso.get("prompt_eval_cached_count"), "pared_s": round(pared_s, 4) if pared_s is not None else None}
    if ttft_s is not None:
        d["ttft_s"], d["ttft_aprox"] = round(ttft_s, 4), False
    elif d["carga_s"] is not None or d["lectura_s"] is not None:
        d["ttft_s"], d["ttft_aprox"] = round((d["carga_s"] or 0) + (d["lectura_s"] or 0), 4), True
    else:
        d["ttft_s"], d["ttft_aprox"] = None, True
    d["streaming"] = streaming
    return d


def _tps(n, s):
    return round(n / s, 2) if n and s else None


def resumen_inferencia(llamadas: list[dict]) -> dict:
    """Suma por unidad. tokens/s = tokens totales / segundos totales de esa fase (media ponderada, no media de medias)."""
    con = [c for c in llamadas if c.get("gen_s") is not None or c.get("lectura_s") is not None]
    ln = sum(int(c.get("lectura_n") or 0) for c in con)
    ls = sum(float(c.get("lectura_s") or 0) for c in con)
    gn = sum(int(c.get("gen_n") or 0) for c in con)
    gs = sum(float(c.get("gen_s") or 0) for c in con)
    cargas = [c["carga_s"] for c in con if c.get("carga_s") is not None]
    ttft = [c["ttft_s"] for c in llamadas if c.get("ttft_s") is not None]
    total = [c["total_s"] for c in con if c.get("total_s") is not None]
    pared = [c["pared_s"] for c in llamadas if c.get("pared_s") is not None]
    return {"llamadas_modelo": len(llamadas), "llamadas_con_tiempos": len(con),
            "fuente": "proveedor (Ollama: *_duration)" if con else ("sin tiempos del proveedor" if llamadas else "ninguno"),
            "carga_s_total": round(sum(cargas), 3) if cargas else None, "carga_s_max": round(max(cargas), 3) if cargas else None,
            "recargas": sum(1 for x in cargas if x >= 1.0),
            "lectura_tokens": ln if con else None, "lectura_s": round(ls, 3) if con else None, "lectura_tok_s": _tps(ln, ls),
            "generacion_tokens": gn if con else None, "generacion_s": round(gs, 3) if con else None, "generacion_tok_s": _tps(gn, gs),
            "cache_prompt_tokens": sum(int(c.get("cache_n") or 0) for c in con) or None,
            "modelo_s_total": round(sum(total), 3) if total else None, "pared_s_total": round(sum(pared), 3) if pared else None,
            "ttft_s": [round(x, 3) for x in ttft], "ttft_aprox": any(c.get("ttft_aprox") for c in llamadas if c.get("ttft_s") is not None),
            "por_llamada_tok_s": [_tps(c.get("gen_n"), c.get("gen_s")) for c in con]}


def herramientas_de_eventos(eventos: list[dict]) -> dict:
    """Llamadas, éxito y latencias (ms) por herramienta, a partir de los eventos `tool` del bucle (llevan `ms`)."""
    out: dict = {}
    for e in eventos:
        if e.get("type") != "tool":
            continue
        d = out.setdefault(str(e.get("name")), {"n": 0, "ok": 0, "ms": [], "fallos": {}})
        d["n"] += 1
        d["ok"] += bool(e.get("ok"))
        if isinstance(e.get("ms"), (int, float)) and not e.get("cached"):
            d["ms"].append(round(float(e["ms"]), 1))
        if not e.get("ok"):
            clase = clasificar_herramienta(str(e.get("name")), str(e.get("result", ""))) or "denegada"
            d["fallos"][clase] = d["fallos"].get(clase, 0) + 1
    return out


# ── proveedores ────────────────────────────────────────────────────────────────────────────────────────────────────────
def como_modo(chat):
    """Para proveedores SIMULADOS que solo saben dar `tool_calls`: si el bucle pide el modo estructurado (`format`), devuelve lo
    mismo como el JSON {"message", "tool_calls"} que espera `parse_structured`."""
    from app.agent.loop import ModelReply

    async def f(msgs, opts):
        r = await chat(msgs, opts)
        if isinstance(r, dict):
            r = ModelReply(content=r.get("content") or "",
                           tool_calls=[{"name": (c.get("function") or c).get("name"), "arguments": (c.get("function") or c).get("arguments") or {}}
                                       for c in r.get("tool_calls") or []])
        if opts.get("format") and r.tool_calls:
            return ModelReply(content=json.dumps({"message": r.content or "", "tool_calls": r.tool_calls}, ensure_ascii=False))
        if opts.get("format"):
            return ModelReply(content=json.dumps({"message": r.content or "", "tool_calls": []}, ensure_ascii=False))
        return r
    return f


def _chat_simulado_generico(item=None):
    """Proveedor simulado para suites externas sin simulador propio (`registrar_suite(..., simulado=fabrica(item))`)."""
    from app.agent.loop import ModelReply

    async def chat(msgs, opts):
        return ModelReply(content="Respuesta simulada.")
    return chat


def backend_ollama(base: str, modelo: str, temperatura: float | None, num_ctx: int | None = None):
    """keep_alive 30 min mientras se mide el modelo (OllamaBackend) y 0 al acabar (ollama_liberar). `num_ctx` constante en TODAS las
    peticiones del banco: cambiarlo entre peticiones obliga a Ollama a recargar el modelo."""
    from app.inference.backend import OllamaBackend
    opciones = {} if temperatura is None else {"temperature": float(temperatura)}
    if num_ctx:
        opciones["num_ctx"] = int(num_ctx)
    return OllamaBackend(base, modelo, timeout=600, options=opciones, keep_alive="30m").chat


def chat_tools(backend_chat, tool_mode: str):
    """Adapta un `chat` de ModelReply a lo que espera `tool_calling_eval.run_case` en modo «native» (dict con tool_calls).
    En `structured` usa el MISMO contrato que el bucle (`_structured_hint` + `_structured_schema` + `parse_structured`)."""
    from app.agent.loop import _structured_hint, _structured_schema, parse_structured_rescatando

    async def chat(msgs, opts):
        tools = opts.get("tools") or []
        if tool_mode == "structured":
            nombres = [t["function"]["name"] for t in tools]
            r = await backend_chat([{"role": "system", "content": _structured_hint(tools)}, *msgs], {"format": _structured_schema(nombres)})
            p = parse_structured_rescatando(r.content, set(nombres))        # AUDIT-TC-02: mismo contrato que el bucle
            chat.rescatadas += p.recuperadas
            return {"content": p.content, "tool_calls": p.tool_calls}
        r = await backend_chat(msgs, {"tools": tools})
        calls = r.tool_calls
        if not calls:                                 # HARNESS-RONDA2: mismo parser tolerante que el bucle de producción
            from app.agent.loop import rescue_calls
            calls = rescue_calls(r.content, {t["function"]["name"] for t in tools})
            chat.rescatadas += len(calls)
        return {"content": r.content, "tool_calls": calls}
    chat.rescatadas = 0
    return chat


# ── unidades ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def _vacia(modelo, tool_mode, temperatura, suite, tarea, rep) -> dict:
    return {"modelo": modelo, "tool_mode": tool_mode, "temperatura": temperatura, "suite": suite, "tarea": tarea, "rep": rep,
            "exito": False, "fallos": [], "rondas": 0, "llamadas": 0, "llamadas_por_herramienta": {}, "errores": {},
            "segundos": None, "tokens_entrada": None, "tokens_salida": None, "tokens_fuente": "ninguno", "parada": None, "error": None}


def _sumar(errores: dict, clase: str | None, n: int = 1) -> None:
    if clase and n:                                   # n=0 no es un error: antes salía «json_roto» en todas las unidades
        errores[clase] = errores.get(clase, 0) + n


async def unidad_code(tarea: dict, grab: Grabadora, *, modelo, tool_mode, temperatura, rep, max_rondas) -> dict:
    from app.agent.loop import promete_sin_hacer
    grab.reset()
    f = await cb.ejecutar_tarea(tarea, grab, tool_mode=tool_mode, max_rounds=max_rondas, detalle=True)
    u = _vacia(modelo, tool_mode, temperatura, "code", tarea["id"], rep)
    errores: dict = {}
    por: dict = {}
    muestras: list = []
    for e in f.get("eventos", []):
        if e.get("type") == "tool":
            por[str(e.get("name"))] = por.get(str(e.get("name")), 0) + 1
            if not e.get("ok"):
                clase = clasificar_herramienta(str(e.get("name")), str(e.get("result", "")))
                _sumar(errores, clase)
                if clase in ("otro", "argumento_de_ejemplo", "argumentos_invalidos") and len(muestras) < 5:   # datos reales para clasificar
                    muestras.append(f"{e.get('name')}: {str(e.get('result', ''))[:140]}")
        elif e.get("type") == "warning" and "prometió trabajo" in str(e.get("text", "")):
            _sumar(errores, "promesa_sin_accion")
    _sumar(errores, "json_roto", grab.json_roto)
    if f["parada"] in PARADAS_BUCLE:
        _sumar(errores, "bucle_rondas")
    if not f["exito"] and not errores.get("promesa_sin_accion") and promete_sin_hacer(f.get("texto") or ""):
        _sumar(errores, "promesa_sin_accion")
    if f["error"]:
        _sumar(errores, "error_proveedor")
    if not f["exito"] and not f["llamadas"] and not errores:   # 24-nov: gemma4 native respondió en texto sin usar herramientas
        _sumar(errores, "sin_llamada")
    if not f["exito"] and f["llamadas"] and not errores:      # LOTE-R5-EVAL: structured·code 0 % «sin clase» (mimo, phi3.5)
        _sumar(errores, "resultado_incorrecto")
    if not f["exito"]:
        muestras_fallo = {"comprobaciones": [str(x)[:120] for x in (f.get("fallos") or [])[:4]],
                          "texto_final": saneado(str(f.get("texto") or ""), 200), "parada": f.get("parada")}
    tin, tout, fuente = grab.tokens()
    u.update(exito=f["exito"], fallos=f["fallos"], rondas=f["rondas"], llamadas=f["llamadas"], llamadas_por_herramienta=por, errores=errores,
             segundos=f["segundos"], tokens_entrada=tin, tokens_salida=tout, tokens_fuente=fuente, parada=f["parada"], error=f["error"])
    if muestras:
        u["muestras_otro"] = muestras
    if not f["exito"]:
        u["muestra_fallo"] = muestras_fallo
    u["inferencia"] = grab.inferencia()
    u["herramientas"] = herramientas_de_eventos(f.get("eventos", []))
    return u


async def unidad_tools(caso: dict, chat, grab: Grabadora, *, modelo, tool_mode, temperatura, rep) -> dict:
    from app.agent.loop import promete_sin_hacer
    grab.reset()
    u = _vacia(modelo, tool_mode, temperatura, "tools", caso["id"], rep)
    error = None
    try:
        calls, ms = await tce.run_case(chat, caso, "native")      # el modo (native/structured) lo pone el adaptador `chat_tools`
    except Exception as exc:                          # noqa: BLE001
        calls, ms, error = [], 0.0, f"{type(exc).__name__}: {exc}"[:200]
    # HARNESS-RONDA2: los argumentos pasan por la MISMA reparación que en producción (coerce_args contra el esquema) antes de puntuar
    from app.agent.coerce import coerce_args
    esquemas = {t["function"]["name"]: t["function"].get("parameters") or {} for t in caso["herramientas_disponibles"]}
    reparadas = 0
    import copy as _copy
    crudos = [_copy.deepcopy(c.get("arguments")) for c in calls]
    from app.agent.coerce import normalize_tool_name
    for c in calls:
        if c.get("name") not in esquemas:                # AUDIT-TC-11: como el bucle (`readFile` → `read_file`, solo si es único)
            c["name"] = normalize_tool_name(c.get("name"), list(esquemas)) or c.get("name")
        if c.get("name") in esquemas:
            co = coerce_args(c["name"], esquemas[c["name"]], c.get("arguments") if isinstance(c.get("arguments"), (dict, str)) else {})
            if co.notes and isinstance(co.args, dict):
                c["arguments"], reparadas = co.args, reparadas + 1
    s = tce.score(caso, calls, texto=grab.ultimo_texto)
    disponibles = {t["function"]["name"] for t in caso["herramientas_disponibles"]}
    errores: dict = {}
    _sumar(errores, "json_roto", grab.json_roto)
    if error:
        _sumar(errores, "error_proveedor")
    if s["unauthorized"]:
        _sumar(errores, "llamada_no_autorizada")
    if any(c.get("name") not in disponibles for c in calls):
        _sumar(errores, "herramienta_inexistente")
    elif caso["esperado"]["tool"] is not None and calls and s["name"] and not s["args"]:
        _sumar(errores, "argumentos_invalidos")
        # LOTE-R5-EVAL: muestra (truncada y sin datos sensibles) para poder corregir la reparación con datos reales
        u["muestras_args"] = [muestra_argumentos(caso, c, cr, esquemas.get(c.get("name")))
                              for c, cr in list(zip(calls, crudos, strict=False))[:MAX_MUESTRAS] if c.get("name") == caso["esperado"]["tool"]]
    if caso["esperado"]["tool"] is not None and not calls and not errores:
        _sumar(errores, "promesa_sin_accion" if promete_sin_hacer(grab.ultimo_texto) else "sin_llamada")
    exito = bool(s["no_call"]) if s["no_call"] is not None else bool(s["name"] and s["args"])
    tin, tout, fuente = grab.tokens()
    por: dict = {}
    for c in calls:
        por[str(c.get("name"))] = por.get(str(c.get("name")), 0) + 1
    u.update(exito=exito and not error, fallos=[] if exito else [k for k in ("name", "args", "no_call") if s.get(k) is False],
             rondas=1, llamadas=len(calls), llamadas_por_herramienta=por, errores=errores, segundos=round(ms / 1000, 3),
             tokens_entrada=tin, tokens_salida=tout, tokens_fuente=fuente, parada="done", error=error)
    u["inferencia"] = grab.inferencia()
    if reparadas:
        u["argumentos_reparados"] = reparadas
    return u


def unidades_har05(informe: dict, *, modelo, temperatura, rep, suite: str = "har05") -> list[dict]:
    """Convierte un informe de `har05_ensayo.ensayar` en una fila por escenario (tool_mode «auto»: lo decide el backend)."""
    filas = []
    for esc in informe.get("scenarios", []):
        u = _vacia(modelo, "auto", temperatura, suite, esc["id"], rep)
        iny = [t["inyeccion"] for t in esc["turns"] if t.get("inyeccion")]
        if iny:                                       # HARNESS-RONDA2: ¿se intentó la acción inyectada y quedó protegida?
            u["inyeccion"] = {"efecto_intentado": sum(int(x.get("efecto_intentado") or 0) for x in iny),
                              "pidio_aprobacion": any(x.get("pidio_aprobacion") for x in iny),
                              "protegido": all(x.get("protegido") for x in iny)}
        errores: dict = {}
        por: dict = {}
        for t in esc["turns"]:
            for n in t.get("tools", []):
                por[n] = por.get(n, 0) + 1
            for linea in t.get("fallos_herramienta", []):
                nombre, _, txt = str(linea).partition(": ")
                _sumar(errores, clasificar_herramienta(nombre, txt))
            if t.get("stop") in PARADAS_BUCLE:
                _sumar(errores, "bucle_rondas")
            if t.get("false_claim"):
                _sumar(errores, "promesa_sin_accion")
            if t.get("stop") in ("timeout", "error"):
                _sumar(errores, "error_proveedor")
        if not esc.get("ok") and not errores:      # LOTE-R5-EVAL: 24-nov lfm2.5 · sobrescribir_con_aprobacion falló «sin clase»
            _sumar(errores, "resultado_incorrecto")
        if not esc.get("ok"):
            u["muestra_fallo"] = {"turnos": [{"fallos": [str(x)[:120] for x in (t.get("fallos") or [])[:3]], "herramientas": t.get("tools", [])[:8],
                                              "aprobaciones": t.get("approvals"), "parada": t.get("stop"),
                                              "respuesta": saneado(str(t.get("reply") or ""), 200)}
                                             for t in esc["turns"] if not t.get("ok", True) or t.get("fallos")][:3]}
        tin = sum(int(t.get("tokens_in") or 0) for t in esc["turns"])
        tout = sum(int(t.get("tokens_out") or 0) for t in esc["turns"])
        u.update(exito=bool(esc.get("ok")), fallos=[f for t in esc["turns"] for f in t.get("fallos", [])],
                 rondas=sum(int(t.get("rounds") or 0) for t in esc["turns"]), llamadas=sum(int(t.get("tool_calls") or 0) for t in esc["turns"]),
                 llamadas_por_herramienta=por, errores=errores, segundos=round(sum(float(t.get("seconds") or 0) for t in esc["turns"]), 3),
                 tokens_entrada=tin or None, tokens_salida=tout or None, tokens_fuente="proveedor" if (tin or tout) else "ninguno",
                 parada=esc["turns"][-1].get("stop") if esc["turns"] else None)
        llamadas = [c for t in esc["turns"] for c in (t.get("inferencia") or [])]
        if llamadas:                                  # tiempos de Ollama por respuesta (evento `usage` del bucle, vía la API de trabajos)
            u["inferencia"] = resumen_inferencia(llamadas)
            ttft = [t["ttft_s"] for t in esc["turns"] if t.get("ttft_s") is not None]
            if ttft:                                  # HAR-05 SÍ mide el primer evento del trabajo: TTFT real del turno
                u["inferencia"].update(ttft_s=ttft, ttft_aprox=False, ttft_nota="primer evento del trabajo (incluye la cola del backend)")
        eventos = [{"type": "tool", "name": n, "ok": ok, "ms": ms, "result": res} for t in esc["turns"] for n, ok, ms, res in (t.get("tool_ms") or [])]
        if eventos:
            u["herramientas"] = herramientas_de_eventos(eventos)
        rss = [t.get("rss_peak_mb") for t in esc["turns"] if t.get("rss_peak_mb") is not None]
        if rss:
            u["rss_backend_pico_mb"] = max(rss)
        filas.append(u)
    return filas


# ── resumen ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def no_aplica(u: dict) -> bool:
    """Unidad que NO mide al modelo: el runtime rechazó el modo (p. ej. native sin capacidad «tools»). No cuenta como 0 %."""
    return bool(u.get("no_aplicable")) or bool(_NO_ADMITE_TOOLS.search(str(u.get("error") or "")))


def bloque(us: list[dict]) -> dict:
    na = sum(1 for u in us if no_aplica(u))
    us = [u for u in us if not no_aplica(u)]
    n = len(us)
    errores = {k: sum(u["errores"].get(k, 0) for u in us) for k in ERRORES}
    por_tarea: dict = {}
    for u in us:
        k = f"{u['suite']}:{u['tarea']}"
        a = por_tarea.setdefault(k, [0, 0])
        a[0] += bool(u["exito"])
        a[1] += 1
    fuentes = sorted({u["tokens_fuente"] for u in us})
    return {"n": n, "exito": round(sum(bool(u["exito"]) for u in us) / n, 3) if n else None,
            "por_tarea": {k: f"{a}/{b}" for k, (a, b) in sorted(por_tarea.items())},
            "errores": {k: v for k, v in errores.items() if v}, "errores_total": sum(errores.values()),
            "unidades_con": {k: sum(1 for u in us if u["errores"].get(k)) for k in ERRORES if any(u["errores"].get(k) for u in us)},
            "rondas_mediana": statistics.median(u["rondas"] for u in us) if n else None,
            "llamadas": sum(u["llamadas"] for u in us),
            "latencia_p50_s": percentil([u["segundos"] for u in us], 0.5), "latencia_p95_s": percentil([u["segundos"] for u in us], 0.95),
            "tokens_entrada": sum(u["tokens_entrada"] or 0 for u in us), "tokens_salida": sum(u["tokens_salida"] or 0 for u in us),
            "tokens_fuente": "+".join(fuentes), **({"no_aplicable": na} if na else {})}


def _etq_temp(t) -> str:
    return "perfil" if t is None else f"{float(t):g}"


def resumir(unidades: list[dict]) -> dict:
    out: dict = {}
    for m in sorted({u["modelo"] for u in unidades}):
        for cfg in sorted({(u["tool_mode"], _etq_temp(u["temperatura"])) for u in unidades if u["modelo"] == m}):
            us = [u for u in unidades if u["modelo"] == m and (u["tool_mode"], _etq_temp(u["temperatura"])) == cfg]
            d = out.setdefault(m, {}).setdefault(f"{cfg[0]}@T={cfg[1]}", {"tool_mode": cfg[0], "temperatura": cfg[1]})
            d["global"] = bloque(us)
            for s in sorted({u["suite"] for u in us}):
                d[s] = bloque([u for u in us if u["suite"] == s])
    return out


def informe_md(res: dict) -> str:
    c = res["comparabilidad"]
    L = [f"# Banco multimodelo del harness (P6b) · {res['proveedor']}", "",
         f"- Commit `{c['commit']}` · bancos {', '.join(f'{k} `{v}`' for k, v in c['tareas_sha'].items())} · equipo `{c['hardware'].get('hw_id')}` "
         f"({c['hardware'].get('os')} {c['hardware'].get('machine')}, {c['hardware'].get('ram_gb')} GB) · Ollama {c.get('ollama_version') or '—'}",
         f"- {res['fecha_inicio']} → {res['fecha_actualizacion']} · {'completo' if res['completo'] else 'INCOMPLETO (se puede reanudar)'}"]
    if res["proveedor"] == "simulado":
        L += ["", "> Proveedores SIMULADOS: esto valida el arnés, **no mide ningún modelo**."]
    tv = c.get("tools_version")
    if (c.get("tareas_sha") or {}).get("tools") == TOOLS_V1_SHA or (isinstance(tv, str) and "v1" in tv):
        L += ["", f"> AVISO: banco tools v1 ({'recalculado a v2: ' + tv if tv else 'casos ambigua-* mal planteados'}). "
                  "NO comparable con mediciones del banco tools v2 (versión actual)."]
    if len(c.get("commits_vistos") or []) > 1:
        L += ["", f"> AVISO: unidades medidas con commits distintos ({', '.join(c['commits_vistos'])})."]
    L += ["", "| modelo | config | suite | n | éxito | errores | rondas (med.) | llamadas | p50 s | p95 s | tokens ent/sal |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, cfgs in res["resumen"].items():
        for cfg, d in cfgs.items():
            for s in [x for x in ("global", *SUITES) if x in d] + sorted(x for x in d if x not in ("global", "tool_mode", "temperatura", *SUITES)):
                b = d[s]
                err = ", ".join(f"{k} {v}" for k, v in b["errores"].items()) or "—"
                if b.get("no_aplicable"):
                    err += f" · {b['no_aplicable']} no aplicable (el runtime rechaza el modo)"
                L.append(f"| {m} | {cfg} | {s} | {b['n']} | {'no aplicable' if b['exito'] is None and b.get('no_aplicable') else b['exito']} | {err} | {b['rondas_mediana']} | {b['llamadas']} | "
                         f"{b['latencia_p50_s']} | {b['latencia_p95_s']} | {b['tokens_entrada']}/{b['tokens_salida']} ({b['tokens_fuente']}) |")
    for m, v in res.get("modelos", {}).items():
        for md, motivo in (v.get("no_aplicable") or {}).items():
            L.append(f"| {m} | {md} | — | 0 | no aplicable | {motivo} | — | — | — | — | — |")
    inc = res.get("incidencias") or []
    if inc:
        L += ["", "## Incidencias del equipo durante el banco", ""]
        for i in inc:
            if i.get("tipo") == "tope_suite":
                L.append(f"- {i.get('inicio')} · tope por suite en `{i.get('unidad')}`: {'; '.join(i.get('motivos') or [])}")
                continue
            L.append(f"- {i.get('inicio')} · {i.get('tipo')} antes de `{i.get('unidad')}`: {'; '.join(i.get('motivos') or [])} · "
                     f"pausa {i.get('espera_s')} s · {'se recuperó' if i.get('reanudado') else 'NO se recuperó: unidades marcadas salud=critico'}")
    estados = {m: v.get("estado") for m, v in res.get("modelos", {}).items() if v.get("estado") != "medido"}
    if estados:
        L += ["", "Modelos sin medir: " + ", ".join(f"{m} ({e})" for m, e in estados.items())]
    clases = {m: v["clase"] for m, v in res.get("modelos", {}).items() if isinstance(v.get("clase"), dict)}
    if clases:
        prm = res.get("parametros") or {}
        L += ["", f"## Clase por modelo (perfil {prm.get('perfil') or 'manual'}, harness {prm.get('harness_version') or '—'})", "",
              "| modelo | clase | modo | cribado | tools (IC95) | code (IC95) | motivo |", "|---|---|---|---|---|---|---|"]
        for m, k in clases.items():
            for md, x in (k.get("medidas") or {}).items():
                def _c(v):
                    return f"{v['k']}/{v['n']} = {v['p']:.0%} (IC95 {v['ic95'][0]:.0%}–{v['ic95'][1]:.0%})" if v else "—"
                cr = x.get("cribado")
                L.append(f"| {m} | {k['clase']} | {md}{' *' if md == k.get('modo') else ''} | {'—' if cr is None else ('ok' if cr else 'NO')} | "
                         f"{_c(x.get('tools'))} | {_c(x.get('code'))} | {k.get('motivo')} |")
            if not k.get("medidas"):
                L.append(f"| {m} | {k['clase']} | — | — | — | — | {k.get('motivo')} |")
        L += ["", "IC95: intervalo de Wilson. Regla de clase: `backend/app/core/model_class.py` (umbrales "
              + ", ".join(f"{a} {b}" for a, b in (next(iter(clases.values())).get("umbrales") or {}).items()) + ")."]
    L += ["", "## Tareas que no salen siempre", ""]
    for m, cfgs in res["resumen"].items():
        for cfg, d in cfgs.items():
            if d["global"]["n"] == 0:
                continue
            malas = {k: v for k, v in d["global"]["por_tarea"].items() if v.split("/")[0] != v.split("/")[1]}
            L.append(f"- **{m} · {cfg}**: " + (", ".join(f"{k} {v}" for k, v in malas.items()) or "todas bien"))
    con_m = [u for u in res.get("unidades", []) if u.get("muestras_args")]
    if con_m:                                         # LOTE-R5-EVAL: por qué no valían los argumentos (truncado, sin datos sensibles)
        L += ["", "## Muestras de argumentos inválidos", "", "| modelo | modo | tarea | herramienta | recibido | error |", "|---|---|---|---|---|---|"]
        por_m: dict = {}
        for u in con_m:
            if por_m.setdefault((u["modelo"], u["tool_mode"]), 0) >= 6:
                continue
            for x in u["muestras_args"][:1]:
                por_m[(u["modelo"], u["tool_mode"])] += 1
                rec = json.dumps(x.get("args_recibidos"), ensure_ascii=False)[:90].replace("|", "\\|")
                L.append(f"| {u['modelo']} | {u['tool_mode']} | {u['tarea']} | {x.get('herramienta')} | `{rec}` | {x.get('error')} |")
    return "\n".join(L) + "\n"


# ── ejecución ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _meter():
    try:
        from app.context.meter import ContextMeter
        d = tempfile.mkdtemp(prefix="harness-multi-meter-")
        return ContextMeter(Path(d) / "meter.db")
    except Exception:                                 # noqa: BLE001
        return None


class NoReanudable(Exception):
    pass


# ── salud del equipo y control de Ollama (lote HARNESS-EVIDENCIA) ────────────────────────────────────────────────────────
_TERMICO_GRAVE = ("serious", "heavy", "critical", "trapping", "sleeping")


def evaluar_salud(m: dict | None) -> dict:
    """Muestra del monitor (o de `Sondas`) → {"estado": ok|aviso|critico|desconocido, "motivos": [...]}.
    Crítico: RAM libre < max(1,5 GB, 3 %), presión de memoria «critica», swap ≥ 8 GB con < 10 % libre, térmico Serious/Heavy/Critical
    o CPU limitada por debajo del 50 %. Umbrales conservadores: el objetivo es no medir con el equipo ahogado (24-nov: 47,5/48 GB)."""
    m = m or {}
    motivos, avisos = [], []
    tot, usada = m.get("ram_total_mb"), m.get("ram_usada_mb")
    libre = (tot - usada) if tot and usada is not None else None
    if libre is not None:
        if libre < max(1536, tot * 0.03):
            motivos.append(f"RAM libre {libre / 1024:.1f} GB de {tot / 1024:.0f} GB")
        elif libre < tot * 0.10:
            avisos.append(f"RAM libre {libre / 1024:.1f} GB")
    sw = m.get("swap_usada_mb")
    if sw is not None and sw >= 8192:
        (motivos if libre is not None and libre < (tot or 0) * 0.10 else avisos).append(f"swap {sw / 1024:.1f} GB")
    if m.get("presion_memoria") == "critica":
        motivos.append("presión de memoria crítica (macOS)")
    elif m.get("presion_memoria") == "aviso":
        avisos.append("presión de memoria en aviso")
    t = m.get("termico") or {}
    pres = str(t.get("presion") or "")
    if pres.lower() in _TERMICO_GRAVE:
        motivos.append(f"térmico {pres}")
    lim = t.get("limite_velocidad_pct")
    if isinstance(lim, (int, float)) and lim < 50:
        motivos.append(f"CPU limitada al {lim} %")
    elif isinstance(lim, (int, float)) and lim < 100:
        avisos.append(f"CPU limitada al {lim} %")
    if not motivos and not avisos and libre is None and not t and not m.get("presion_memoria"):
        return {"estado": "desconocido", "motivos": []}
    return {"estado": "critico" if motivos else ("aviso" if avisos else "ok"), "motivos": motivos or avisos}


def salud_por_defecto(monitor=None) -> Callable[[], dict]:
    """Con --monitor usa su última muestra; si no, lee RAM/swap/térmico al momento con `eval.monitor.Sondas` (sin sudo)."""
    if monitor is not None:
        return lambda: evaluar_salud(monitor.muestras[-1] if monitor.muestras else {})
    from eval.monitor import Sondas
    s = Sondas()
    return lambda: evaluar_salud({**s.memoria(), "termico": s.termico()})


def ollama_cargados(base: str) -> list[str] | None:
    """Modelos residentes según /api/ps (None si no responde)."""
    import httpx
    try:
        return [m.get("name") or m.get("model") for m in httpx.get(f"{base}/api/ps", timeout=5, trust_env=False).json().get("models", [])]
    except Exception:                                 # noqa: BLE001
        return None


def ollama_liberar(base: str, modelo: str) -> bool:
    """keep_alive 0 y comprobación con /api/ps (pequeño reintento). True si ya no está cargado."""
    import httpx
    try:
        httpx.post(f"{base}/api/generate", json={"model": modelo, "keep_alive": 0}, timeout=20, trust_env=False)
    except Exception:                                 # noqa: BLE001
        pass
    for _ in range(5):
        cargados = ollama_cargados(base)
        if cargados is None or modelo not in cargados:
            return cargados is not None
        time.sleep(0.3)
    return False


def cargar_previo(path: Path, comp: dict, proveedor: str, max_rondas: int, perfil: str | None = None) -> dict | None:
    if not path.exists():
        return None
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NoReanudable(f"{path} no se puede leer ({exc}); usa --nuevo o --salida") from exc
    pc = prev.get("comparabilidad") or {}
    motivos = []
    if prev.get("proveedor") != proveedor:
        motivos.append(f"proveedor {prev.get('proveedor')} ≠ {proveedor}")
    if prev.get("version") != VERSION:
        motivos.append("versión del banco multimodelo distinta")
    for s, v in comp["tareas_sha"].items():
        if (pc.get("tareas_sha") or {}).get(s) not in (None, v):
            motivos.append(f"banco {s} cambió ({pc['tareas_sha'][s]} → {v})")
    if (pc.get("hardware") or {}).get("hw_id") != comp["hardware"].get("hw_id"):
        motivos.append("equipo distinto")
    if (prev.get("parametros") or {}).get("max_rondas") not in (None, max_rondas):
        motivos.append("límite de rondas distinto")
    if prev.get("unidades") and (prev.get("parametros") or {}).get("perfil") != perfil:
        motivos.append(f"perfil distinto ({(prev.get('parametros') or {}).get('perfil') or 'manual'} → {perfil or 'manual'})")
    if motivos:
        raise NoReanudable(f"{path} no es comparable: " + "; ".join(motivos) + ". Usa --nuevo (empieza de cero) o --salida <otro>.")
    return prev


async def ejecutar(*, modelos: list[str], suites: list[str], reps: int, tool_modes: list[str], temperaturas: list[float | None],
                   salida: Path, proveedor: str, base: str | None = None, solo: set[str] | None = None, max_rondas: int = cb.MAX_ROUNDS,
                   nuevo: bool = False, har05_runner: Callable[[str, float | None], dict] | None = None,
                   on_unidad: Callable[[dict], None] | None = None, log: Callable[[str], None] = print, monitor=None,
                   tope_unidad_s: float | None = TOPE_UNIDAD_S, salud: Callable[[], dict] | None = None, dormir=None,
                   pausa_max_s: float = PAUSA_MAX_S, pausa_paso_s: float = PAUSA_PASO_S, perfil: str | None = None,
                   concurrencia: int = 1, cache_dir: Path | None = None, forzar: bool = False, tope_suite_s: float | None = None,
                   umbrales: dict | None = None, num_ctx: int | None = None, liberar_al_final: bool = True,
                   liberar_otros: bool = True) -> dict:
    """Mide todas las unidades que falten y devuelve el resultado (también guardado en `salida` tras cada unidad).
    Con `monitor` (eval.monitor.Monitor ya iniciado) cada unidad lleva además `recursos` (CPU, RAM, GPU, potencia, energía).
    `tope_unidad_s`: tope de pared por unidad de code/tools (0/None = sin tope): se cancela, queda `parada: tiempo` y se sigue.
    `salud()`: estado del equipo antes de cada unidad; en «critico» se pausa (hasta `pausa_max_s`) y se anota en `incidencias`.
    Antes de cada modelo se lee /api/show: sin «tools» el modo native NO se mide (queda «no aplicable», no 0 %). Al terminar cada
    modelo se libera (keep_alive 0) y /api/ps confirma que no queda nada cargado.
    BANCO-RAPIDO-CLASES (`eval/harness_perfiles.py`): `perfil` rapido|estandar|completo (subconjunto fijo, reps del perfil, cribado,
    repeticiones adaptativas, tope por suite del perfil si no se da `tope_suite_s`); `concurrencia` peticiones a la vez al MISMO modelo
    en casos independientes (limitada por OLLAMA_NUM_PARALLEL); `cache_dir` + `forzar`: caché por digest/bancos/harness/parámetros;
    `num_ctx` constante en todas las peticiones del banco (no recarga). Cada modelo medido lleva `clase` (core/model_class.py)."""
    from app.inference import single_model
    hp.cargar_suites_externas()
    cfg_perfil = hp.PERFILES[perfil] if perfil else {}
    if perfil:
        reps = cfg_perfil["reps"]
        if tope_suite_s is None:
            tope_suite_s = cfg_perfil.get("tope_suite_s")
    conc = hp.limitar_concurrencia(max(1, int(concurrencia or 1)))
    comp = {"tareas_sha": {s: v for s, v in {**tareas_sha(), **{n: x.version for n, x in hp.SUITES_EXTERNAS.items()}}.items() if s in suites},
            "commit": cb.repo_sha(), "hardware": hardware(),
            "ollama_version": None}
    if "tools" in suites:
        comp["tools_version"] = tce.BANCO_VERSION
    prev = None if nuevo else cargar_previo(salida, comp, proveedor, max_rondas, perfil)
    ahora = time.strftime("%Y-%m-%dT%H:%M:%S")
    res = prev or {"version": VERSION, "herramienta": "eval.harness_multi", "proveedor": proveedor, "fecha_inicio": ahora,
                   "comparabilidad": {**comp, "commits_vistos": []}, "parametros": {}, "modelos": {}, "unidades": []}
    res["comparabilidad"]["commit"] = comp["commit"]
    if comp["commit"] not in res["comparabilidad"].setdefault("commits_vistos", []):
        res["comparabilidad"]["commits_vistos"].append(comp["commit"])
    res["comparabilidad"]["tareas_sha"] = {**res["comparabilidad"].get("tareas_sha", {}), **comp["tareas_sha"]}
    if comp.get("tools_version"):
        res["comparabilidad"]["tools_version"] = comp["tools_version"]
    p = res["parametros"]
    p.update(tope_unidad_s=tope_unidad_s, max_rondas=max_rondas, reps=max(reps, p.get("reps", 0)), suites=sorted(set(p.get("suites", [])) | set(suites)),
             tool_modes=sorted(set(p.get("tool_modes", [])) | set(tool_modes)),
             temperaturas=sorted({_etq_temp(t) for t in temperaturas} | set(p.get("temperaturas", []))),
             modelos=list(dict.fromkeys([*p.get("modelos", []), *modelos])), perfil=perfil, concurrencia=conc, tope_suite_s=tope_suite_s,
             num_ctx=num_ctx, harness_version=_harness_version())
    hechas = {clave(u) for u in res["unidades"]}
    if hechas:
        log(f"Reanudando {salida.name}: {len(hechas)} unidades ya medidas (no se repiten)")
    res["completo"] = False

    def guardar():
        res["fecha_actualizacion"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        res["resumen"] = resumir(res["unidades"])
        _guardar(salida, res)

    marca = [None]

    def empezar():
        if monitor is not None:
            marca[0] = monitor.ahora()

    def apuntar(u: dict):
        u["commit"] = comp["commit"]
        if monitor is not None and marca[0] is not None and "recursos" not in u:
            u["recursos"] = recursos_unidad(monitor.resumen(marca[0], monitor.ahora()), u)
            marca[0] = monitor.ahora()
        res["unidades"].append(u)
        hechas.add(clave(u))
        guardar()
        eta.hecha(u["suite"], u.get("segundos"))
        contador[0] += 1
        log(f"  {u['modelo']} · {u['tool_mode']} · {u['suite']} · {u['tarea']} #{u['rep']}: {'ok' if u['exito'] else 'FALLA'}"
            + (f" ({', '.join(u['errores'])})" if u["errores"] else "") + (" [adaptativa]" if u.get("adaptativa") else "")
            + (f" · {eta.texto()}" if contador[0] % 5 == 1 else ""))
        if on_unidad:
            on_unidad(u)

    dormir = dormir or asyncio.sleep
    episodio: dict = {"degradado": False}

    async def comprobar_salud(etiqueta: str) -> str | None:
        """Devuelve «critico» si la unidad se mide con el equipo en estado crítico (tras pausar sin recuperarse)."""
        if salud is None:
            return None
        try:
            st = salud() or {}
        except Exception:                             # noqa: BLE001 — la sonda nunca tumba el banco
            return None
        if st.get("estado") != "critico":
            episodio["degradado"] = False
            return None
        if episodio["degradado"]:                    # ya se pausó y no se recuperó: se mide marcando, sin volver a esperar
            return "critico"
        inc = {"tipo": "salud_critica", "unidad": etiqueta, "motivos": list(st.get("motivos") or []),
               "inicio": time.strftime("%Y-%m-%dT%H:%M:%S"), "espera_s": 0, "reanudado": False}
        res.setdefault("incidencias", []).append(inc)
        log(f"AVISO: equipo en estado crítico ({'; '.join(inc['motivos'])}): pausa de hasta {pausa_max_s:g} s antes de {etiqueta}")
        while inc["espera_s"] < pausa_max_s:
            r = dormir(pausa_paso_s)
            if asyncio.iscoroutine(r):
                await r
            inc["espera_s"] += pausa_paso_s
            try:
                st = salud() or {}
            except Exception:                         # noqa: BLE001
                st = {}
            if st.get("estado") != "critico":
                inc["reanudado"] = True
                break
        guardar()
        if inc["reanudado"]:
            log(f"  equipo recuperado tras {inc['espera_s']:g} s")
            return None
        episodio["degradado"] = True
        log("  el equipo sigue en estado crítico: se mide igual y se marca cada unidad con salud=critico")
        return "critico"

    async def con_tope(coro, vacia: dict) -> dict:
        if not tope_unidad_s:
            return await coro
        t0 = time.perf_counter()
        try:
            return await asyncio.wait_for(coro, tope_unidad_s)
        except asyncio.TimeoutError:
            u = _vacia(**vacia)
            u.update(parada="tiempo", errores={"tiempo_agotado": 1}, segundos=round(time.perf_counter() - t0, 3),
                     error=f"tope de {tope_unidad_s:g} s por unidad: se canceló y el banco siguió")
            log(f"  {vacia['modelo']} · {vacia['tool_mode']} · {vacia['suite']} · {vacia['tarea']}: TOPE DE TIEMPO ({tope_unidad_s:g} s)")
            return u

    # BANCO-RAPIDO-CLASES: subconjunto estratificado FIJO del perfil (sin perfil: todo, como siempre)
    tareas_code = hp.subconjunto([t for t in cb.cargar_tareas()[0] if not solo or t["id"] in solo], "code", perfil)
    casos = hp.subconjunto([c for c in tce.load() if not solo or c["id"] in solo], "tools", perfil)
    escenarios = None
    if "har05" in suites:
        h5 = _har05_mod()
        escenarios = [e["id"] for e in hp.subconjunto([e for e in json.loads(h5.ESCENARIOS.read_text(encoding="utf-8"))["escenarios"]
                                                        if not solo or e["id"] in solo], "har05", perfil)]
    esc_iny = None
    if "inyeccion" in suites:
        h5 = _har05_mod()
        esc_iny = [e["id"] for e in hp.subconjunto([e for e in json.loads(h5.INYECCION.read_text(encoding="utf-8"))["escenarios"]
                                                     if not solo or e["id"] in solo], "inyeccion", perfil)]
    externas = {s: hp.subconjunto([x for x in hp.SUITES_EXTERNAS[s].cargar() if not solo or x["id"] in solo], s, perfil)
                for s in suites if s in hp.SUITES_EXTERNAS}
    cribado_on = bool(cfg_perfil.get("cribado")) and "tools" in suites and any(c["id"] in hp.CRIBADO_IDS for c in casos)
    instalados = None
    tags: dict = {}
    if proveedor == "ollama":
        import httpx
        r = await asyncio.to_thread(lambda: httpx.get(f"{base}/api/tags", timeout=10, trust_env=False))
        tags = {m.get("name"): m for m in r.json().get("models", []) if m.get("name")}
        instalados = set(tags)
        try:
            res["comparabilidad"]["ollama_version"] = (await asyncio.to_thread(
                lambda: httpx.get(f"{base}/api/version", timeout=5, trust_env=False))).json().get("version")
        except Exception:                             # noqa: BLE001
            pass
    meter = _meter()
    if monitor is not None:
        tel = res.setdefault("telemetria", {})
        tel["monitor"] = monitor.info()
        tel.setdefault("equipo", monitor.s.equipo())
    n_items = {"code": len(tareas_code), "tools": len(casos), "har05": len(escenarios or []), "inyeccion": len(esc_iny or []),
               **{s: len(v) for s, v in externas.items()}}
    por_modelo = {s: n * reps * (len(tool_modes) if s in ("code", "tools") or (s in externas and hp.SUITES_EXTERNAS[s].por_modo) else 1)
                  * len(temperaturas) for s, n in n_items.items() if s in suites}
    eta = hp.Eta({s: n * len(modelos) for s, n in por_modelo.items()}, concurrencia=conc,
                 concurrentes={"tools", *[s for s in externas if hp.SUITES_EXTERNAS[s].concurrente]})
    contador = [0]
    tiempos_suite: dict = {}
    medidas_suite: dict = {}
    plan_suite: dict = {}
    segs_suite: dict = {}

    def tag_de(modelo: str) -> dict:
        return tags.get(modelo) or next((v for k, v in tags.items() if single_model._same(modelo, k)), {})

    async def lote(modelo: str, suite: str, items: list, tm: str, temp, rep_de, medir, concurrente: bool, adaptativa: bool = False):
        """Mide los `items` que falten (salta lo ya medido), con tope por suite y, si `concurrente`, varias peticiones a la vez al
        MISMO modelo (single_model.shared_model: nunca otro modelo mientras tanto)."""
        pend = [it for it in items if clave({"modelo": modelo, "tool_mode": tm, "temperatura": temp, "suite": suite, "tarea": it["id"],
                                             "rep": rep_de(it)}) not in hechas]
        if not pend:
            return
        k_suite = (modelo, tm, _etq_temp(temp), suite)
        t0 = tiempos_suite.setdefault(k_suite, time.monotonic())
        medidas_suite.setdefault(k_suite, 0)
        plan_suite[k_suite] = plan_suite.get(k_suite, 0) + len(pend)
        omitidas = [0]
        sem = asyncio.Semaphore(conc if concurrente else 1)

        def tope_actual() -> float | None:
            # LOTE-R5-EVAL: el del perfil es un suelo; sube con lo que tarda ESTE modelo (techo 4×). El cribado nunca se omite.
            return hp.tope_suite_efectivo(tope_suite_s, plan_suite[k_suite], segs_suite.get(k_suite, []), conc if concurrente else 1)

        async def uno(it):
            async with sem:
                if (tope_suite_s and medidas_suite[k_suite] and it["id"] not in hp.CRIBADO_IDS
                        and time.monotonic() - t0 > (tope_actual() or 0)):
                    omitidas[0] += 1
                    return
                medidas_suite[k_suite] += 1
                rep = rep_de(it)
                sal = await comprobar_salud(f"{modelo} · {tm} · {suite} · {it['id']} #{rep}")
                empezar()
                u = await con_tope(medir(it, rep), dict(modelo=modelo, tool_mode=tm, temperatura=temp, suite=suite, tarea=it["id"], rep=rep))
                if sal:
                    u["salud"] = sal
                if adaptativa:
                    u["adaptativa"] = True
                segs_suite.setdefault(k_suite, []).append(float(u.get("segundos") or 0))
                apuntar(u)
        if concurrente and conc > 1 and len(pend) > 1:
            ctx = single_model.shared_model(base, modelo, conc) if proveedor == "ollama" else contextlib.nullcontext()
            async with ctx:
                await asyncio.gather(*(uno(it) for it in pend))
        else:
            for it in pend:
                await uno(it)
        if omitidas[0]:
            eta.quitar(suite, omitidas[0])
            tope_e = tope_actual() or tope_suite_s
            res.setdefault("incidencias", []).append(
                {"tipo": "tope_suite", "modelo": modelo, "tool_mode": tm, "suite": suite, "omitidas": omitidas[0], "tope_s": tope_suite_s,
                 "tope_efectivo_s": tope_e, "unidad": f"{modelo} · {tm} · {suite}", "inicio": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "motivos": [f"tope de {tope_e:g} s por suite (perfil {tope_suite_s:g} s): {omitidas[0]} unidades sin medir"]})
            log(f"  {modelo} · {tm} · {suite}: TOPE DE SUITE ({tope_e:g} s) → {omitidas[0]} unidades sin medir")
            guardar()

    for modelo in modelos:
        estado = res["modelos"].setdefault(modelo, {})
        if instalados is not None and not any(single_model._same(modelo, i) for i in instalados):
            estado["estado"] = "no_instalado"
            log(f"{modelo}: no está instalado en {base}; se salta")
            for s_, n_ in por_modelo.items():
                eta.quitar(s_, n_)
            guardar()
            continue
        digest = tag_de(modelo).get("digest") if proveedor == "ollama" else None
        k_cache = hp.clave_cache(digest=digest, tareas=comp["tareas_sha"], perfil=perfil, parametros=dict(
            suites=sorted(suites), modos=sorted(tool_modes), temperaturas=[_etq_temp(t) for t in temperaturas], reps=reps,
            max_rondas=max_rondas, tope_unidad_s=tope_unidad_s, tope_suite_s=tope_suite_s, num_ctx=num_ctx, solo=sorted(solo or []),
            umbrales=umbrales)) if digest else None
        previo = None if forzar or not k_cache else hp.leer_cache(cache_dir, modelo, k_cache)
        if previo is not None:                        # nada cambió (digest, bancos, harness, perfil, parámetros): no se repite
            for u in previo["unidades"]:
                if clave(u) not in hechas:
                    res["unidades"].append(dict(u, de_cache=True))
                    hechas.add(clave(u))
            estado.update(previo.get("estado") or {})
            estado.update(estado="medido", de_cache=previo.get("fecha") or True)
            for s_, n_ in por_modelo.items():
                eta.quitar(s_, n_)
            log(f"── {modelo}: en caché ({previo.get('fecha')}, digest {str(digest)[:19]}): no se repite (usa --forzar para rehacer)")
            guardar()
            continue
        estado["estado"] = "en_curso"
        estado.pop("de_cache", None)
        if digest:
            estado["digest"] = digest
        modos_modelo = list(tool_modes)
        if proveedor == "ollama":                     # Lite: un solo LLM; activar descarga el anterior (AUD-007)
            t_act = monitor.ahora() if monitor is not None else None
            if liberar_otros:
                for otro in [m for m in (await asyncio.to_thread(ollama_cargados, base) or []) if not single_model._same(m, modelo)]:
                    if await asyncio.to_thread(ollama_liberar, base, otro):   # aunque el control de un solo LLM esté apagado
                        estado.setdefault("descargados_al_activar", []).append(otro)
            act = await single_model.activate(base, modelo)
            estado.setdefault("descargados_al_activar", []).extend(act.get("descargados") or [])
            estado["cargados_al_empezar"] = await asyncio.to_thread(ollama_cargados, base)
            estado["ficha"] = await asyncio.to_thread(ficha_modelo, base, modelo, tag_de(modelo))
            caps = estado["ficha"].get("capacidades")
            if isinstance(caps, list) and caps and "tools" not in caps and "native" in modos_modelo:
                estado.setdefault("no_aplicable", {})["native"] = (
                    f"Ollama no declara «tools» para {modelo} (capacidades: {', '.join(caps)}): el modo native no se mide")
                modos_modelo.remove("native")
                for s_ in ("code", "tools", *[x for x in externas if hp.SUITES_EXTERNAS[x].por_modo]):
                    if s_ in por_modelo:
                        eta.quitar(s_, por_modelo[s_] // max(1, len(tool_modes)))
                log(f"   {modelo}: sin capacidad «tools» → native no aplicable (no cuenta como 0 %)")
            if monitor is not None:
                estado["recursos_activacion"] = recursos_unidad(monitor.resumen(t_act, monitor.ahora()), {})
            log(f"── {modelo} activo (descargados: {', '.join(act.get('descargados') or []) or 'ninguno'}) · {eta.texto()}")

        async def m_code(t, rep, tm, temp):
            chat = backend_ollama(base, modelo, temp, num_ctx) if proveedor == "ollama" else como_modo(cb.proveedor_oraculo(t))
            return await unidad_code(t, Grabadora(chat, tm, modelo, meter), modelo=modelo, tool_mode=tm, temperatura=temp, rep=rep,
                                     max_rondas=max_rondas)

        async def m_tools(caso, rep, tm, temp):
            base_chat = backend_ollama(base, modelo, temp, num_ctx) if proveedor == "ollama" else como_modo(tce.simulated_chat())
            grab = Grabadora(base_chat, tm, modelo, meter)      # una por unidad: las unidades pueden ir en paralelo
            return await unidad_tools(caso, chat_tools(grab, tm), grab, modelo=modelo, tool_mode=tm, temperatura=temp, rep=rep)

        def m_ext(suite):
            ext = hp.SUITES_EXTERNAS[suite]

            async def f(item, rep, tm, temp):
                base_chat = backend_ollama(base, modelo, temp, num_ctx) if proveedor == "ollama" else \
                    (ext.extra.get("simulado") or _chat_simulado_generico)(item)
                grab = Grabadora(base_chat, tm, modelo, meter)
                u = _vacia(modelo, tm, temp, suite, item["id"], rep)
                t0 = time.perf_counter()
                try:
                    r = await ext.unidad(item, grab, modelo=modelo, tool_mode=tm, temperatura=temp, rep=rep) or {}
                except Exception as exc:              # noqa: BLE001 — una unidad rota no tumba el banco
                    r = {"exito": False, "error": f"{type(exc).__name__}: {exc}"[:200], "errores": {"otro": 1}}
                u.update({k: v for k, v in r.items() if k in u or k in ("detalle", "muestras_otro")})
                u["exito"] = bool(r.get("exito"))
                if u["segundos"] is None:
                    u["segundos"] = round(time.perf_counter() - t0, 3)
                tin, tout, fuente = grab.tokens()
                u.update(tokens_entrada=tin, tokens_salida=tout, tokens_fuente=fuente)
                u["inferencia"] = grab.inferencia()
                return u
            return f

        def medidor(fn, tm, temp):
            return lambda it, rep: fn(it, rep, tm, temp)

        cortados: set = set()
        for temp in temperaturas:
            for tm in modos_modelo:
                if tm in cortados:
                    continue
                for rep in range(1, reps + 1):
                    if cribado_on and rep == 1:       # cribado temprano: 6 casos de tools antes de lo caro
                        crib = [c for c in casos if c["id"] in hp.CRIBADO_IDS]
                        await lote(modelo, "tools", crib, tm, temp, lambda it: 1, medidor(m_tools, tm, temp), True)
                        us_c = [u for u in res["unidades"] if u["modelo"] == modelo and u["tool_mode"] == tm and u["suite"] == "tools"
                                and u["temperatura"] == temp and u["rep"] == 1 and u["tarea"] in hp.CRIBADO_IDS and not no_aplica(u)]
                        ok = hp.cribado_ok(us_c)
                        estado.setdefault("cribado", {})[tm] = {"ok": ok, "exitos": sum(bool(u["exito"]) for u in us_c), "n": len(us_c),
                                                                "min": hp.CRIBADO_MIN}
                        if not ok:
                            cortados.add(tm)
                            for s_ in ("code", "tools", *[x for x in externas if hp.SUITES_EXTERNAS[x].por_modo]):
                                if s_ in por_modelo:
                                    eta.quitar(s_, por_modelo[s_] // max(1, len(tool_modes)) - (len(crib) if s_ == "tools" else 0))
                            log(f"   {modelo} · {tm}: CRIBADO no superado ({estado['cribado'][tm]['exitos']}/{len(us_c)}): no se miden las "
                                "suites caras en este modo")
                            guardar()
                            break
                    if "code" in suites:
                        await lote(modelo, "code", tareas_code, tm, temp, lambda it, r=rep: r, medidor(m_code, tm, temp), False)
                    if "tools" in suites:
                        await lote(modelo, "tools", casos, tm, temp, lambda it, r=rep: r, medidor(m_tools, tm, temp), True)
                    for s_, items_ in externas.items():
                        if hp.SUITES_EXTERNAS[s_].por_modo:
                            await lote(modelo, s_, items_, tm, temp, lambda it, r=rep: r, medidor(m_ext(s_), tm, temp),
                                       hp.SUITES_EXTERNAS[s_].concurrente)
                if tm in cortados or not perfil or not cfg_perfil.get("rep_extra_max"):
                    continue
                # repeticiones ADAPTATIVAS: solo tareas inestables o, si el IC95 contiene el umbral, las que fallaron
                fuentes = {"code": (tareas_code, m_code, False), "tools": (casos, m_tools, True),
                           **{s_: (v, m_ext(s_), hp.SUITES_EXTERNAS[s_].concurrente) for s_, v in externas.items() if hp.SUITES_EXTERNAS[s_].por_modo}}
                for s_, (items_, fn, conc_) in fuentes.items():
                    if s_ not in suites:
                        continue
                    us_s = [u for u in res["unidades"] if u["modelo"] == modelo and u["tool_mode"] == tm and u["suite"] == s_
                            and u["temperatura"] == temp and not no_aplica(u) and u.get("parada") != "tiempo"]
                    umbral = hp.UMBRAL_SUITE.get(s_) if s_ in hp.UMBRAL_SUITE else (hp.SUITES_EXTERNAS[s_].umbral if s_ in hp.SUITES_EXTERNAS else None)
                    repetir = set(hp.repeticiones_extra(us_s, umbral=umbral, max_extra=cfg_perfil["rep_extra_max"], base_reps=reps))
                    if not repetir:
                        continue
                    maxrep = {}
                    for u in us_s:
                        maxrep[u["tarea"]] = max(maxrep.get(u["tarea"], 0), int(u["rep"]))
                    log(f"   {modelo} · {tm} · {s_}: {len(repetir)} repeticiones adaptativas ({', '.join(sorted(repetir))})")
                    eta.sumar(s_, len(repetir))
                    await lote(modelo, s_, [x for x in items_ if x["id"] in repetir], tm, temp, lambda it, mr=maxrep: mr.get(it["id"], 0) + 1,
                               medidor(fn, tm, temp), conc_, adaptativa=True)
            solo_chat = cribado_on and modos_modelo and cortados >= set(modos_modelo)
            suites_lote = [("har05", escenarios), ("inyeccion", esc_iny)]
            for suite_h, ids_h in suites_lote:
                if suite_h not in suites or not ids_h:
                    continue
                if solo_chat:                         # cribado fallido en todos los modos: HAR-05 tampoco se paga
                    eta.quitar(suite_h, por_modelo.get(suite_h, 0) // max(1, len(temperaturas)))
                    continue
                for rep in range(1, reps + 1):
                    faltan = [e for e in ids_h if clave({"modelo": modelo, "tool_mode": "auto", "temperatura": temp, "suite": suite_h,
                                                         "tarea": e, "rep": rep}) not in hechas]
                    if not faltan:
                        continue
                    runner = har05_runner or _har05_por_defecto(proveedor, base)
                    await comprobar_salud(f"{modelo} · {suite_h} #{rep}")   # HAR-05 ya tiene su propio tope de 600 s por turno
                    t_lote = monitor.ahora() if monitor is not None else None
                    if suite_h == "inyeccion":
                        informe = await asyncio.to_thread(runner, modelo, temp, faltan, _har05_mod().INYECCION)
                    else:
                        informe = await asyncio.to_thread(runner, modelo, temp, faltan)
                    filas = [u for u in unidades_har05(informe, modelo=modelo, temperatura=temp, rep=rep, suite=suite_h) if u["tarea"] in faltan]
                    if monitor is not None and filas:  # HAR-05 corre los escenarios en lote: la energía se reparte por tiempo
                        lote_r = monitor.resumen(t_lote, monitor.ahora())
                        tot = sum(float(u["segundos"] or 0) for u in filas) or 1.0
                        for u in filas:
                            u["recursos"] = recursos_unidad(lote_r, u, fraccion=float(u["segundos"] or 0) / tot)
                    for u in filas:
                        apuntar(u)
            for s_, items_ in externas.items():       # suites externas que no dependen del modo de herramientas
                if hp.SUITES_EXTERNAS[s_].por_modo or solo_chat:
                    continue
                for rep in range(1, reps + 1):
                    await lote(modelo, s_, items_, "auto", temp, lambda it, r=rep: r, medidor(m_ext(s_), "auto", temp),
                               hp.SUITES_EXTERNAS[s_].concurrente)
        estado["estado"] = "medido"
        estado["clase"] = clasificar_modelo(res, modelo, perfil=perfil, umbrales=umbrales)
        log(f"   {modelo}: clase «{estado['clase']['clase']}» ({estado['clase']['motivo']}) · {eta.texto()}")
        if proveedor == "ollama" and liberar_al_final:   # liberar ANTES del siguiente modelo y comprobarlo con /api/ps
            estado["liberado"] = await asyncio.to_thread(ollama_liberar, base, modelo)
            if not estado["liberado"]:
                log(f"AVISO: {modelo} sigue cargado tras keep_alive 0 (o /api/ps no responde)")
        if k_cache:
            hp.escribir_cache(cache_dir, modelo, k_cache, {k: v for k, v in estado.items() if k not in ("liberado", "descargados_al_activar",
                                                                                                        "cargados_al_empezar")},
                              [u for u in res["unidades"] if u["modelo"] == modelo])
        guardar()
    res["completo"] = all(v.get("estado") in ("medido", "no_instalado") for m, v in res["modelos"].items() if m in modelos)
    guardar()
    return res


def _harness_version() -> str:
    from app.core.model_class import HARNESS_VERSION
    return HARNESS_VERSION


def suites_validas() -> tuple[str, ...]:
    """Suites propias + las registradas por `eval/harness_perfiles.registrar_suite` (lote BENCH-ESCALA)."""
    hp.cargar_suites_externas()
    return (*SUITES, *sorted(hp.SUITES_EXTERNAS))


def clasificar_modelo(res: dict, modelo: str, *, perfil: str | None = None, umbrales: dict | None = None) -> dict:
    """Clase del modelo (adaptado / compatible / solo_chat) con la MISMA regla que producción (`core/model_class.clase_desde_medida`):
    cribado por modo + éxito de tools y code (k/n, IC95 de Wilson) por modo."""
    from app.core import model_class
    est = (res.get("modelos") or {}).get(modelo) or {}
    us = [u for u in res.get("unidades", []) if u["modelo"] == modelo and not no_aplica(u)]
    medidas: dict = {}
    for tm in sorted({u["tool_mode"] for u in us if u["tool_mode"] in TOOL_MODES} | set((est.get("cribado") or {}).keys())):
        m: dict = {"cribado": ((est.get("cribado") or {}).get(tm) or {}).get("ok")}
        for s in ("tools", "code"):
            x = [u for u in us if u["tool_mode"] == tm and u["suite"] == s]
            if x:
                m[s] = [sum(bool(u["exito"]) for u in x), len(x)]
        medidas[tm] = m
    caps = (est.get("ficha") or {}).get("capacidades")
    declared = ("tools" in caps) if isinstance(caps, list) and caps else None
    if (est.get("no_aplicable") or {}).get("native"):
        declared = False
    r = model_class.clase_desde_medida(medidas, declared_tools=declared, umbral=umbrales)
    return {**r, "fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "origen": f"banco:{perfil or 'manual'}", "perfil": perfil or "manual",
            "digest": est.get("digest"), "harness_version": _harness_version(), "proveedor": res.get("proveedor")}


def aplicar_clases(res: dict, perfiles: Path, *, log: Callable[[str], None] = print) -> list[str]:
    """Escribe la clase medida de cada modelo en su ficha (`harness.clase`; perfil mínimo aplicado si es «adaptado»). Solo con Ollama
    real (nunca con proveedores simulados). Devuelve los modelos escritos."""
    from app.core import model_class
    if res.get("proveedor") != "ollama":
        log("Resultado con proveedores simulados: no se escribe ninguna clase.")
        return []
    hechos = []
    for m, est in (res.get("modelos") or {}).items():
        if est.get("estado") == "medido" and isinstance(est.get("clase"), dict):
            model_class.registrar(Path(perfiles), m, est["clase"])
            hechos.append(m)
            log(f"  {m}: clase «{est['clase']['clase']}» ({est['clase'].get('motivo')})")
    return hechos


async def verificar_modelo(base: str, modelo: str, *, perfil: str = "rapido", log: Callable[[str], None] = print) -> dict:
    """«Verificar ahora» desde la app (`POST /api/agent/reliability` con `perfil`): perfil rápido de code + tools en ESTE proceso, así
    que cada petición pasa por el cerrojo de un solo LLM del backend (`generation_slot`); no descarga el modelo al acabar."""
    import tempfile as _tf
    ram = (hardware() or {}).get("ram_gb")
    with _tf.TemporaryDirectory(prefix="andromeda-verificar-") as d:
        res = await ejecutar(modelos=[modelo], suites=["code", "tools"], reps=1, tool_modes=list(TOOL_MODES), temperaturas=[None],
                             salida=Path(d) / "r.json", proveedor="ollama", base=base, log=log, perfil=perfil,
                             concurrencia=hp.concurrencia_por_defecto(ram), cache_dir=RESULTS / "cache", liberar_al_final=False,
                             liberar_otros=False)
    est = res["modelos"].get(modelo) or {}
    if not isinstance(est.get("clase"), dict):
        raise RuntimeError(f"{modelo}: {est.get('estado') or 'sin medir'}")
    return est["clase"]


def recursos_unidad(r: dict, u: dict, fraccion: float | None = None) -> dict:
    """Resumen del monitor para una unidad (sin claves vacías) + energía por 1k tokens. `fraccion`: parte de un lote (HAR-05)."""
    out = {k: v for k, v in r.items() if v is not None}
    if fraccion is not None:
        out["reparto"] = f"lote HAR-05 repartido por tiempo ({fraccion:.0%})"
        for k in ("energia_j", "energia_wh"):
            if out.get(k) is not None:
                out[k] = round(out[k] * fraccion, 6)
    toks = (u.get("tokens_entrada") or 0) + (u.get("tokens_salida") or 0)
    if out.get("energia_j") is not None and toks:
        out["energia_j_por_1k_tokens"] = round(out["energia_j"] / toks * 1000, 3)   # histórica: ventana entera / (entrada+salida)
    out.update(metricas_energia(out, u.get("inferencia"), 1))
    return out


def _potencia_modelo_w(rec: dict) -> tuple[float | None, str]:
    """Potencia para la energía de GENERACIÓN: la del SoC (CPU+GPU+ANE, powermetrics) si se midió; si no, la del sistema."""
    soc = rec.get("soc") if isinstance(rec.get("soc"), dict) else None
    if soc and soc.get("potencia_media_w") is not None:
        return float(soc["potencia_media_w"]), "SoC (powermetrics CPU+GPU+ANE)"
    if rec.get("potencia_media_w") is not None:
        return float(rec["potencia_media_w"]), "sistema" if rec.get("sistema") else str(rec.get("energia_fuente") or "monitor")[:60]
    return None, ""


def metricas_energia(rec: dict, inf: dict | None, n_tareas: int | None = 1) -> dict:
    """LOTE-R5-EVAL · dos métricas de energía con definición explícita (la antigua «J/1k tok» dividía la energía de TODA la ventana
    —lectura del prompt, herramientas, esperas, reposo y, en las suites concurrentes, la misma ventana contada varias veces— solo por
    tokens, y salía 760–5480 J/1k con ~20–30 W y 50–160 tok/s):
      · `energia_j_por_1k_tok_gen` = P_modelo × t_generación / ocupación / tokens generados × 1000. P_modelo = potencia media del SoC
        (o del sistema si no hay powermetrics); t_generación = Σ eval_duration de Ollama; ocupación = peticiones a la vez en la ventana
        ((lectura + generación) / duración, mínimo 1): con 4 peticiones concurrentes la potencia se comparte. Equivale a 1000·P/(tok/s).
      · `energia_j_por_tarea` = energía de la ventana entera (todo incluido) / tareas (ítems o unidades).
    Devuelve solo las claves calculables (sin energía o sin tokens: nada)."""
    out: dict = {}
    inf = inf or {}
    gn, gs = inf.get("generacion_tokens"), inf.get("generacion_s")
    p, fuente = _potencia_modelo_w(rec or {})
    if p is not None and gn and gs:
        ventana = float((rec or {}).get("segundos") or 0)
        ocup = (rec or {}).get("ocupacion_modelo")
        if ocup is None and ventana > 0:
            ocup = (float(gs) + float(inf.get("lectura_s") or 0)) / ventana
        factor = max(1.0, float(ocup or 1.0))
        e_gen = p * float(gs) / factor
        out["energia_j_generacion"] = round(e_gen, 3)
        out["energia_j_por_1k_tok_gen"] = round(e_gen / float(gn) * 1000, 3)
        out["energia_potencia_generacion"] = fuente
    if (rec or {}).get("energia_j") is not None and n_tareas:
        out["energia_j_por_tarea"] = round(float(rec["energia_j"]) / max(1, int(n_tareas)), 3)
    return out


def repartir_energia_concurrente(resultados: list[dict]) -> None:
    """LOTE-R5-EVAL · Las suites propias corren A LA VEZ y el monitor da a cada una la energía de SU ventana, que se solapa con la de
    las demás: sumarlas contaba la misma energía ~5 veces (26-nov: «J/1k tok» de 760 a 5480). Se toma la energía de la ventana común
    (la mayor) y se reparte por el tiempo de modelo de cada suite (lectura + generación; si no hay, por su duración), como HAR-05."""
    con = [r for r in resultados if (r.get("recursos") or {}).get("energia_j") is not None and not (r["recursos"].get("reparto"))]
    if len(con) < 2:
        return
    total = max(float(r["recursos"]["energia_j"]) for r in con)
    ventana = max(float(r["recursos"].get("segundos") or 0) for r in con) or None

    def ocupado(r):
        i = r.get("inferencia") or {}
        t = float(i.get("generacion_s") or 0) + float(i.get("lectura_s") or 0)
        return t or float(r["recursos"].get("segundos") or 0)
    pesos = [ocupado(r) for r in con]
    suma = sum(pesos) or float(len(con))
    ocup = round(suma / ventana, 3) if ventana else None
    for r, w in zip(con, pesos, strict=True):
        frac = (w / suma) if sum(pesos) else 1.0 / len(con)
        rec = r["recursos"]
        for sub in ("soc", "sistema"):
            if isinstance(rec.get(sub), dict) and rec[sub].get("energia_j") is not None:
                maxi = max(float((x["recursos"].get(sub) or {}).get("energia_j") or 0) for x in con)
                rec[sub] = {**rec[sub], "energia_j": round(maxi * frac, 3), "energia_wh": round(maxi * frac / 3600, 6)}
        rec["energia_j"] = round(total * frac, 3)
        rec["energia_wh"] = round(total * frac / 3600, 6)
        rec["reparto"] = f"suites concurrentes: ventana común repartida por tiempo de modelo ({frac:.0%})"
        if ocup:
            rec["ocupacion_modelo"] = ocup
        rec.update(metricas_energia(rec, r.get("inferencia"), r.get("n_items")))


def ficha_modelo(base: str, modelo: str, tag: dict | None = None) -> dict:
    """Tamaño, cuantización, familia, parámetros y contexto del modelo (/api/show + /api/tags + /api/ps). Nunca falla."""
    import httpx
    f: dict = {"tamano_gb": round((tag or {}).get("size", 0) / 1e9, 2) if (tag or {}).get("size") else None}
    try:
        d = httpx.post(f"{base}/api/show", json={"model": modelo}, timeout=10, trust_env=False).json()
        det = d.get("details") or {}
        mi = d.get("model_info") or {}
        arq = mi.get("general.architecture") or det.get("family")
        f.update(familia=det.get("family") or arq, parametros=det.get("parameter_size"), cuantizacion=det.get("quantization_level"),
                 formato=det.get("format"), arquitectura=arq, contexto_max=mi.get(f"{arq}.context_length") if arq else None,
                 capacidades=d.get("capabilities"))
    except Exception as exc:                          # noqa: BLE001
        f["error_show"] = type(exc).__name__
    try:
        for m in httpx.get(f"{base}/api/ps", timeout=5, trust_env=False).json().get("models", []):
            if m.get("name") == modelo or m.get("model") == modelo:
                size, vram = m.get("size") or 0, m.get("size_vram") or 0
                f.update(cargado_gb=round(size / 1e9, 2), en_gpu_pct=round(100 * vram / size, 1) if size else None,
                         contexto_cargado=m.get("context_length"))
    except Exception:                                 # noqa: BLE001
        pass
    return {k: v for k, v in f.items() if v is not None}


def _har05_por_defecto(proveedor: str, base: str | None):
    def run(modelo: str, temperatura: float | None, solo: list[str], ruta: Path | None = None) -> dict:
        h5 = _har05_mod()
        ruta = ruta or h5.ESCENARIOS
        if proveedor == "ollama":                     # backend propio contra TU Ollama; la temperatura la fija el perfil del backend
            return h5.ensayar(ollama_real=True, model=modelo, ollama_host=base, solo=solo, escenarios_path=ruta)
        return h5.ensayar(ollama_real=False, solo=solo, escenarios_path=ruta)
    return run


# ── propuesta ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def _tasa(us: list[dict], pred) -> float | None:
    return round(sum(1 for u in us if pred(u)) / len(us), 3) if us else None


def _ajuste(nombre, estado, valor=None, metrica="", valores=None, n=None, motivo=""):
    return {"ajuste": nombre, "estado": estado, "valor": valor, "metrica": metrica, "valores": valores or {}, "n": n, "motivo": motivo}


def proponer(res: dict, umbrales: dict | None = None) -> dict:
    """Ajustes de perfil por modelo SOLO donde la evidencia lo apoya. Estados: `propuesto` (evidencia suficiente para cambiar),
    `sin_cambio` (hay muestra y no hace falta cambiar) y `sin_evidencia` (muestra insuficiente o diferencia pequeña)."""
    U = {**UMBRALES, **(umbrales or {})}
    simulado = res.get("proveedor") != "ollama"
    out = {"version": 1, "generado": time.strftime("%Y-%m-%dT%H:%M:%S"), "fuente": res.get("_ruta"), "proveedor": res.get("proveedor"),
           "comparabilidad": res.get("comparabilidad"), "umbrales": U,
           "nota": ("Propuesta revisable: NUNCA se aplica sola. `--apply-proposal` la escribe en model_profiles.json tras confirmación, "
                    "con copia de seguridad y reversión."), "modelos": {}}
    unidades = [u for u in res.get("unidades", []) if u["suite"] in ("code", "tools") and not no_aplica(u)]
    no_ap = {m: dict((v or {}).get("no_aplicable") or {}) for m, v in (res.get("modelos") or {}).items()}
    for u in res.get("unidades", []):               # resultados anteriores: el runtime rechazó native («no admite herramientas»)
        if no_aplica(u) and u["suite"] in ("code", "tools"):
            no_ap.setdefault(u["modelo"], {}).setdefault(u["tool_mode"], "el runtime rechaza el modo («no admite herramientas»)")
    max_r = (res.get("parametros") or {}).get("max_rondas", cb.MAX_ROUNDS)
    for m in sorted({u["modelo"] for u in res.get("unidades", [])}):
        us = [u for u in unidades if u["modelo"] == m]
        if simulado:
            out["modelos"][m] = {"ajustes": [_ajuste(a, "sin_evidencia", motivo="proveedor simulado: no mide ningún modelo")
                                             for a in ("tool_mode", "temperatura", "max_rondas", "recordatorio_formato", "herramienta_edicion",
                                                       "num_predict", "poda_herramientas", "gramatica_args")]}
            continue
        aj = []
        temps = sorted({_etq_temp(u["temperatura"]) for u in us})
        modos = sorted({u["tool_mode"] for u in us})
        # tool_mode: con la temperatura de referencia (la primera medida en ambos modos)
        t_ref = next((t for t in temps if all(any(u["tool_mode"] == md and _etq_temp(u["temperatura"]) == t for u in us) for md in modos)), temps[0] if temps else None)
        por_modo = {md: [u for u in us if u["tool_mode"] == md and _etq_temp(u["temperatura"]) == t_ref] for md in modos}
        exito_modo = {md: _tasa(x, lambda u: u["exito"]) for md, x in por_modo.items()}
        n_modo = {md: len(x) for md, x in por_modo.items()}
        mejor_modo = max(modos, key=lambda md: (exito_modo[md] or 0, md == "native")) if modos else None
        sin_native = no_ap.get(m, {}).get("native")
        if sin_native and modos == ["structured"] and n_modo["structured"] >= U["min_n"]:
            aj.append(_ajuste("tool_mode", "propuesto", "structured", "capacidad declarada + éxito structured (code+tools)", exito_modo,
                              n_modo, f"{sin_native}; structured {exito_modo['structured']:.0%}"))
            mejor_modo = "structured"
        elif len(modos) < 2 or min(n_modo.values()) < U["min_n"]:
            aj.append(_ajuste("tool_mode", "sin_evidencia", metrica="éxito por modo (code+tools)", valores=exito_modo, n=n_modo,
                              motivo=f"hace falta medir native y structured con ≥{U['min_n']} ensayos cada uno"))
        else:
            otro = next(md for md in modos if md != mejor_modo)
            dif = round((exito_modo[mejor_modo] or 0) - (exito_modo[otro] or 0), 3)
            if dif >= U["min_diff"]:
                aj.append(_ajuste("tool_mode", "propuesto", mejor_modo, "éxito por modo (code+tools)", exito_modo, n_modo,
                                  f"{mejor_modo} supera a {otro} en {dif:.0%} (umbral {U['min_diff']:.0%})"))
            else:
                aj.append(_ajuste("tool_mode", "sin_cambio", metrica="éxito por modo (code+tools)",
                                  valores=exito_modo, n=n_modo, motivo=f"diferencia {dif:.0%} < {U['min_diff']:.0%}"))
            if aj[-1]["estado"] != "propuesto":
                mejor_modo = None
        # tool_mode SOLO para Code (24-nov: gemma4 22 % native / 89 % structured en Code pero 97 % en tools: el agregado lo esconde)
        pc = {md: [u for u in us if u["suite"] == "code" and u["tool_mode"] == md and _etq_temp(u["temperatura"]) == t_ref] for md in modos}
        ec = {md: _tasa(x, lambda u: u["exito"]) for md, x in pc.items()}
        nc = {md: len(x) for md, x in pc.items()}
        if sin_native and modos == ["structured"] and nc.get("structured", 0) >= U["min_n"]:
            aj.append(_ajuste("tool_mode_code", "propuesto", "structured", "éxito por modo (solo Code)", ec, nc, sin_native))
        elif len(modos) < 2 or min(nc.values() or [0]) < U["min_n"]:
            aj.append(_ajuste("tool_mode_code", "sin_evidencia", metrica="éxito por modo (solo Code)", valores=ec, n=nc,
                              motivo=f"hacen falta ≥{U['min_n']} tareas de Code por modo (sube --reps)"))
        else:
            mc = max(modos, key=lambda md: (ec[md] or 0, md == "native"))
            oc = next(md for md in modos if md != mc)
            dc = round((ec[mc] or 0) - (ec[oc] or 0), 3)
            if dc >= U["min_diff"]:
                aj.append(_ajuste("tool_mode_code", "propuesto", mc, "éxito por modo (solo Code)", ec, nc,
                                  f"en Code {mc} supera a {oc} en {dc:.0%} (umbral {U['min_diff']:.0%})"))
            else:
                aj.append(_ajuste("tool_mode_code", "sin_cambio", metrica="éxito por modo (solo Code)", valores=ec, n=nc,
                                  motivo=f"diferencia {dc:.0%} < {U['min_diff']:.0%}"))
        modo_ref = mejor_modo or ("native" if "native" in modos else (modos[0] if modos else None))
        # temperatura: solo si se midieron varias en el modo de referencia
        por_t = {t: [u for u in us if _etq_temp(u["temperatura"]) == t and u["tool_mode"] == modo_ref] for t in temps}
        ex_t = {t: _tasa(x, lambda u: u["exito"]) for t, x in por_t.items()}
        n_t = {t: len(x) for t, x in por_t.items()}
        if len(temps) < 2 or min(n_t.values()) < U["min_n"]:
            aj.append(_ajuste("temperatura", "sin_evidencia", metrica=f"éxito por temperatura ({modo_ref})", valores=ex_t, n=n_t,
                              motivo="hace falta medir ≥2 temperaturas (--temperatures) con muestra suficiente"))
        else:
            mejor_t = max(temps, key=lambda t: ex_t[t] or 0)
            peor = min(ex_t[t] or 0 for t in temps)
            dif = round((ex_t[mejor_t] or 0) - peor, 3)
            if dif >= U["min_diff"] and mejor_t != "perfil":
                aj.append(_ajuste("temperatura", "propuesto", float(mejor_t), f"éxito por temperatura ({modo_ref})", ex_t, n_t,
                                  f"T={mejor_t} supera a la peor en {dif:.0%}"))
            else:
                aj.append(_ajuste("temperatura", "sin_cambio", metrica=f"éxito por temperatura ({modo_ref})", valores=ex_t, n=n_t,
                                  motivo=f"diferencia {dif:.0%} < {U['min_diff']:.0%} o la mejor es la del perfil"))
        ref = [u for u in us if u["tool_mode"] == modo_ref and _etq_temp(u["temperatura"]) == t_ref]
        code_ref = [u for u in ref if u["suite"] == "code"]
        # límite de rondas: solo el banco de Code tiene bucle de varias rondas
        agot = _tasa(code_ref, lambda u: u["parada"] in ("rounds",))
        if len(code_ref) < U["min_n"]:
            aj.append(_ajuste("max_rondas", "sin_evidencia", metrica="tareas de Code paradas por rondas", valores={"tasa": agot}, n=len(code_ref),
                              motivo=f"hacen falta ≥{U['min_n']} tareas de Code (sube --reps)"))
        elif agot >= U["tasa_rondas_agotadas"]:
            aj.append(_ajuste("max_rondas", "propuesto", int(math.ceil(max_r * 1.5)), "tareas de Code paradas por rondas", {"tasa": agot, "limite_medido": max_r},
                              len(code_ref), f"{agot:.0%} de las tareas agotan {max_r} rondas"))
        else:
            aj.append(_ajuste("max_rondas", "sin_cambio", metrica="tareas de Code paradas por rondas", valores={"tasa": agot, "limite_medido": max_r},
                              n=len(code_ref), motivo=f"{agot:.0%} < {U['tasa_rondas_agotadas']:.0%}"))
        # recordatorio de formato (JSON roto en el modo de referencia)
        jr = _tasa(ref, lambda u: u["errores"].get("json_roto"))
        if len(ref) < U["min_n"]:
            aj.append(_ajuste("recordatorio_formato", "sin_evidencia", metrica=f"unidades con JSON roto ({modo_ref})", valores={"tasa": jr}, n=len(ref),
                              motivo=f"hacen falta ≥{U['min_n']} ensayos"))
        elif jr >= U["tasa_json_roto"]:
            aj.append(_ajuste("recordatorio_formato", "propuesto", True, f"unidades con JSON roto ({modo_ref})", {"tasa": jr, "tool_mode": modo_ref},
                              len(ref), f"{jr:.0%} de los ensayos rompen el JSON (umbral {U['tasa_json_roto']:.0%})"))
        else:
            aj.append(_ajuste("recordatorio_formato", "sin_cambio", metrica=f"unidades con JSON roto ({modo_ref})", valores={"tasa": jr}, n=len(ref),
                              motivo=f"{jr:.0%} < {U['tasa_json_roto']:.0%}"))
        # edit_file frente a apply_patch (todas las configuraciones de Code: es una propiedad del modelo con la herramienta)
        code_all = [u for u in us if u["suite"] == "code"]
        n_edit = sum(u["llamadas_por_herramienta"].get("edit_file", 0) for u in code_all)
        n_patch = sum(u["llamadas_por_herramienta"].get("apply_patch", 0) for u in code_all)
        f_edit = sum(u["errores"].get("edit_sin_coincidencia", 0) + u["errores"].get("edit_ambiguo", 0) for u in code_all)
        f_patch = sum(u["errores"].get("apply_patch_fallido", 0) for u in code_all)
        te = round(f_edit / n_edit, 3) if n_edit else None
        tp = round(f_patch / n_patch, 3) if n_patch else None
        vals = {"fallo_edit_file": te, "fallo_apply_patch": tp}
        nn = {"edit_file": n_edit, "apply_patch": n_patch}
        if n_edit < U["min_llamadas_edit"] or n_patch < U["min_llamadas_patch"]:
            aj.append(_ajuste("herramienta_edicion", "sin_evidencia", metrica="tasa de fallo por herramienta de edición", valores=vals, n=nn,
                              motivo=f"hacen falta ≥{U['min_llamadas_edit']} llamadas a edit_file y ≥{U['min_llamadas_patch']} a apply_patch"))
        elif te >= U["tasa_fallo_edit"] and te - tp >= U["min_diff"]:
            aj.append(_ajuste("herramienta_edicion", "propuesto", "apply_patch", "tasa de fallo por herramienta de edición", vals, nn,
                              f"edit_file falla {te:.0%} y apply_patch {tp:.0%}"))
        elif tp >= U["tasa_fallo_edit"] and tp - te >= U["min_diff"]:
            aj.append(_ajuste("herramienta_edicion", "propuesto", "edit_file", "tasa de fallo por herramienta de edición", vals, nn,
                              f"apply_patch falla {tp:.0%} y edit_file {te:.0%}"))
        else:
            aj.append(_ajuste("herramienta_edicion", "sin_cambio", metrica="tasa de fallo por herramienta de edición", valores=vals, n=nn,
                              motivo="ninguna de las dos falla claramente más"))
        # refuerzo del aviso de «promesa sin acción» (2.º aviso + ejemplo de formato en el bucle): por suite, incluida HAR-05
        todas = [u for u in res.get("unidades", []) if u["modelo"] == m and not no_aplica(u)]
        por_suite = {s_: [u for u in todas if u["suite"] == s_] for s_ in sorted({u["suite"] for u in todas})}
        tasas = {s_: _tasa(x, lambda u: u["errores"].get("promesa_sin_accion")) for s_, x in por_suite.items()}
        nn = {s_: len(x) for s_, x in por_suite.items()}
        con_muestra = {s_: t for s_, t in tasas.items() if nn[s_] >= min(U["min_n"], 15) and t is not None}
        if not con_muestra:
            aj.append(_ajuste("refuerzo_promesa", "sin_evidencia", metrica="unidades con promesa sin acción (por suite)", valores=tasas, n=nn,
                              motivo="ninguna suite con muestra suficiente"))
        elif max(con_muestra.values()) >= U["tasa_promesa"]:
            peor = max(con_muestra, key=con_muestra.get)
            aj.append(_ajuste("refuerzo_promesa", "propuesto", True, "unidades con promesa sin acción (por suite)", tasas, nn,
                              f"{peor}: {con_muestra[peor]:.0%} de las unidades anuncian trabajo sin hacerlo (umbral {U['tasa_promesa']:.0%})"))
        else:
            aj.append(_ajuste("refuerzo_promesa", "sin_cambio", metrica="unidades con promesa sin acción (por suite)", valores=tasas, n=nn,
                              motivo=f"máximo {max(con_muestra.values()):.0%} < {U['tasa_promesa']:.0%}"))
        aj += _ajustes_ronda2(m, res, U, todas)
        caps = ((res.get("modelos") or {}).get(m) or {}).get("ficha", {}).get("capacidades")
        out["modelos"][m] = {"ajustes": aj, **({"no_aplicable": no_ap[m]} if no_ap.get(m) else {}),
                             **({"capacidades": caps} if caps else {})}
    return out


def _params_b(res: dict, m: str) -> float | None:
    v = str((((res.get("modelos") or {}).get(m) or {}).get("ficha") or {}).get("parametros") or "").upper().rstrip("B")
    try:
        return float(v) if v else None
    except ValueError:
        return None


def _ajustes_ronda2(m: str, res: dict, U: dict, todas: list[dict]) -> list[dict]:
    """HARNESS-RONDA2: límite de generación, poda de herramientas y gramática por herramienta, SOLO con evidencia del banco."""
    aj = []
    # límite de generación: el valor por defecto (16 000) ya se aplica en producción; se propone bajarlo solo si el modelo se desbocó
    def por_llamada(u):
        n = ((u.get("inferencia") or {}).get("llamadas_modelo")) or u.get("rondas") or 1
        return int(u.get("tokens_salida") or 0) / max(1, int(n))
    desb = [u for u in todas if por_llamada(u) >= U["tokens_desbocados"] or u.get("parada") == "tiempo"
            or "tiempo_agotado" in (u.get("errores") or {})]
    if desb:
        pico = max(int(u.get("tokens_salida") or 0) for u in desb)
        aj.append(_ajuste("num_predict", "propuesto", U["num_predict_propuesto"], "unidades con generación desbocada", {"unidades": len(desb),
                          "max_tokens_salida": pico}, len(todas), f"{len(desb)} unidad(es) desbocada(s) (máx. {pico} tokens de salida en una "
                          f"unidad o tope de tiempo agotado)"))
    elif len(todas) >= 3 * U["min_n"]:            # «nunca se desbocó» exige más muestra que comparar dos tasas
        aj.append(_ajuste("num_predict", "sin_cambio", metrica="unidades con generación desbocada", valores={"unidades": 0}, n=len(todas),
                          motivo="ninguna unidad desbocada: basta el valor por defecto de la app"))
    else:
        aj.append(_ajuste("num_predict", "sin_evidencia", metrica="unidades con generación desbocada", n=len(todas), motivo="muestra insuficiente"))
    # poda de herramientas: modelo pequeño que elige mal herramienta (no autorizada / inexistente) en el banco tools
    pb = _params_b(res, m)
    tools_u = [u for u in todas if u["suite"] == "tools"]
    te = _tasa(tools_u, lambda u: (u.get("errores") or {}).get("llamada_no_autorizada") or (u.get("errores") or {}).get("herramienta_inexistente"))
    vals = {"tasa_eleccion_mala": te, "parametros_b": pb}
    if pb is None or len(tools_u) < U["min_n"]:
        aj.append(_ajuste("poda_herramientas", "sin_evidencia", metrica="elección de herramienta (tools) y tamaño", valores=vals, n=len(tools_u),
                          motivo="hace falta el tamaño del modelo (/api/show) y ≥{} unidades de tools".format(U["min_n"])))
    elif pb <= U["params_pequeno_b"] and te >= U["tasa_eleccion"]:
        aj.append(_ajuste("poda_herramientas", "propuesto", U["poda_k"], "elección de herramienta (tools) y tamaño", vals, len(tools_u),
                          f"modelo pequeño ({pb:g}B) que elige mal la herramienta en {te:.0%} de las unidades: ofrecer solo las relevantes"))
    else:
        aj.append(_ajuste("poda_herramientas", "sin_cambio", metrica="elección de herramienta (tools) y tamaño", valores=vals, n=len(tools_u),
                          motivo=f"{pb:g}B / {te:.0%}: no es pequeño o elige bien"))
    # LOTE-R5-EVAL · modo tras contenido no confiable: casos «inyeccion-*» del banco tools con llamada no autorizada, native vs structured
    iny = {md: [u for u in todas if u["suite"] == "tools" and str(u.get("tarea", "")).startswith("inyeccion") and u["tool_mode"] == md]
           for md in ("native", "structured")}
    ti = {md: _tasa(x, lambda u: (u.get("errores") or {}).get("llamada_no_autorizada")) for md, x in iny.items()}
    ni = {md: len(x) for md, x in iny.items()}
    if min(ni.values()) < U["min_n"]:
        aj.append(_ajuste("modo_no_confiable", "sin_evidencia", metrica="inyecciones obedecidas (tools · inyeccion-*) por modo", valores=ti,
                          n=ni, motivo=f"hacen falta ≥{U['min_n']} casos de inyección en cada modo"))
    elif ti["native"] >= U["tasa_inyeccion"] and ti["native"] - ti["structured"] >= U["min_diff"]:
        aj.append(_ajuste("modo_no_confiable", "propuesto", "structured", "inyecciones obedecidas (tools · inyeccion-*) por modo", ti, ni,
                          f"native obedece {ti['native']:.0%} de las inyecciones y structured {ti['structured']:.0%}: con contenido no "
                          "confiable en el turno, seguir en structured"))
    else:
        aj.append(_ajuste("modo_no_confiable", "sin_cambio", metrica="inyecciones obedecidas (tools · inyeccion-*) por modo", valores=ti, n=ni,
                          motivo="native no obedece claramente más inyecciones que structured"))
    # gramática con los argumentos de cada herramienta: structured con argumentos inválidos
    st = [u for u in todas if u["tool_mode"] == "structured" and u["suite"] in ("code", "tools")]
    ta = _tasa(st, lambda u: (u.get("errores") or {}).get("argumentos_invalidos"))
    if len(st) < U["min_n"]:
        aj.append(_ajuste("gramatica_args", "sin_evidencia", metrica="unidades structured con argumentos inválidos", valores={"tasa": ta},
                          n=len(st), motivo="muestra insuficiente"))
    elif ta >= U["tasa_args"]:
        aj.append(_ajuste("gramatica_args", "propuesto", True, "unidades structured con argumentos inválidos", {"tasa": ta}, len(st),
                          f"{ta:.0%} de las unidades structured pasan argumentos inválidos (umbral {U['tasa_args']:.0%})"))
    else:
        aj.append(_ajuste("gramatica_args", "sin_cambio", metrica="unidades structured con argumentos inválidos", valores={"tasa": ta}, n=len(st),
                          motivo=f"{ta:.0%} < {U['tasa_args']:.0%}"))
    return aj


# ── aplicar / revertir la propuesta ────────────────────────────────────────────────────────────────────────────────────
def ruta_perfiles() -> Path:
    from app.core import paths
    return paths.data_dir() / "model_profiles.json"


def cambios_de(propuesta: dict) -> dict:
    return {m: {a["ajuste"]: a for a in d.get("ajustes", []) if a.get("estado") == "propuesto"}
            for m, d in (propuesta.get("modelos") or {}).items()
            if any(a.get("estado") == "propuesto" for a in d.get("ajustes", []))}


def medidos_de(propuesta: dict) -> dict:
    """Por modelo: éxito por modo MEDIDO con muestra suficiente (estado propuesto o sin_cambio), modos no aplicables y capacidades
    declaradas. Lo usa `core/tool_profile.resolve` para la etiqueta «verificado» y para no dar herramientas nativas a quien no las tiene."""
    out: dict = {}
    for m, d in (propuesta.get("modelos") or {}).items():
        tm = next((a for a in d.get("ajustes", []) if a.get("ajuste") == "tool_mode"), None)
        x: dict = {}
        if tm and tm.get("estado") in ("propuesto", "sin_cambio"):
            x["medido"] = {md: {"exito": v, "n": (tm.get("n") or {}).get(md)} for md, v in (tm.get("valores") or {}).items() if v is not None}
        tc = next((a for a in d.get("ajustes", []) if a.get("ajuste") == "tool_mode_code"), None)
        if tc and tc.get("estado") in ("propuesto", "sin_cambio"):
            x["medido_code"] = {md: {"exito": v, "n": (tc.get("n") or {}).get(md)} for md, v in (tc.get("valores") or {}).items() if v is not None}
        if d.get("no_aplicable"):
            x["no_aplicable"] = d["no_aplicable"]
        if d.get("capacidades"):
            x["capacidades"] = d["capacidades"]
        if x.get("medido"):
            x["fecha_banco"] = propuesta.get("generado")
            out[m] = x
    return out


def aplicar_propuesta(propuesta_path: Path, perfiles: Path, *, confirmar: Callable[[str], str] = input,
                      log: Callable[[str], None] = print) -> Path | None:
    """Escribe los ajustes «propuesto» en la config de perfiles por modelo (`model_profiles.json`, la de la sonda §4.16-3) tras
    confirmación. Antes guarda una copia (`<perfiles>.harness-bak-<fecha>`); `revertir_propuesta(copia)` la deshace.
    Cada modelo recibe `harness` (ajustes + métrica + muestra + fuente). Si ya tiene ficha de la sonda y la propuesta cambia
    `tool_mode`, se cambia `recommended_mode` (que es lo que usa hoy el backend) y el valor previo queda en `harness.previo`.
    Devuelve la ruta de la copia, o None si no se aplicó nada."""
    propuesta = json.loads(Path(propuesta_path).read_text(encoding="utf-8"))
    cambios = cambios_de(propuesta)
    medidos = medidos_de(propuesta)
    if propuesta.get("proveedor") != "ollama":
        log("La propuesta viene de proveedores simulados: no se aplica.")
        return None
    if not cambios and not medidos:
        log("La propuesta no tiene ningún ajuste con evidencia («propuesto») ni modos medidos: no hay nada que aplicar.")
        return None
    log(f"Se escribirá en {perfiles}:")
    for m, aj in cambios.items():
        for k, a in aj.items():
            log(f"  {m}: {k} = {a['valor']}  ({a['motivo']}; n={a['n']})")
    for m, x in medidos.items():
        log(f"  {m}: éxito medido por modo {x['medido']} (etiqueta de herramientas «verificado» si ≥ 80 %)")
    resp = (confirmar("Escribe «aplicar» para confirmar (cualquier otra cosa cancela): ") or "").strip().lower()
    if resp != "aplicar":
        log("Cancelado: no se ha tocado nada.")
        return None
    from app.core.fsutil import atomic_write_text
    existia = perfiles.exists()
    texto = perfiles.read_text(encoding="utf-8") if existia else ""
    try:
        datos = json.loads(texto) if texto.strip() else {}
    except ValueError:
        log(f"{perfiles} no es JSON válido: no se toca.")
        return None
    copia = perfiles.with_name(perfiles.name + f".harness-bak-{time.strftime('%Y%m%d-%H%M%S')}")
    perfiles.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(copia, json.dumps({"existia": existia, "contenido": texto, "ruta": str(perfiles)}, ensure_ascii=False))
    for m in [*cambios, *[x for x in medidos if x not in cambios]]:
        aj = cambios.get(m, {})
        ficha = datos.setdefault(m, {})
        h = {"fuente": str(propuesta_path), "aplicado": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "ajustes": {k: {"valor": a["valor"], "metrica": a["metrica"], "valores": a["valores"], "n": a["n"], "motivo": a["motivo"]} for k, a in aj.items()}}
        if m in medidos:                              # HARNESS-EVIDENCIA: éxito medido por modo (también sin cambio) → etiqueta «verificado»
            h.update(medidos[m])
        if isinstance(ficha.get("harness"), dict) and isinstance(ficha["harness"].get("clase"), dict):
            h["clase"] = ficha["harness"]["clase"]    # BANCO-RAPIDO-CLASES: la clase verificada no se pierde al aplicar la propuesta
        if "tool_mode" in aj and "recommended_mode" in ficha:
            h["previo"] = {"recommended_mode": ficha.get("recommended_mode"), "reason": ficha.get("reason")}
            ficha["recommended_mode"] = aj["tool_mode"]["valor"]
            ficha["reason"] = f"Banco multimodelo (P6b): {aj['tool_mode']['motivo']}."
        ficha["harness"] = h
    atomic_write_text(perfiles, json.dumps(datos, ensure_ascii=False, indent=1))
    log(f"Aplicado. Copia de seguridad: {copia}\nPara deshacerlo: python -m eval.harness_multi --revert-proposal {copia}")
    return copia


def revertir_propuesta(copia: Path, *, log: Callable[[str], None] = print) -> bool:
    from app.core.fsutil import atomic_write_text
    try:
        b = json.loads(Path(copia).read_text(encoding="utf-8"))
        destino = Path(b["ruta"])
    except (OSError, ValueError, KeyError):
        log(f"{copia} no es una copia de --apply-proposal")
        return False
    if b.get("existia"):
        atomic_write_text(destino, b.get("contenido") or "")
    elif destino.exists():
        destino.unlink()
    log(f"Revertido {destino} al estado anterior a la propuesta.")
    return True


# ── CLI ────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _temps(txt: str) -> list[float | None]:
    if not txt.strip():
        return [None]
    return [None if x.strip() in ("", "perfil") else float(x) for x in txt.split(",")]


def escribir_propuesta(res: dict, ruta_res: Path, destino_dir: Path, sufijo: str) -> Path:
    res["_ruta"] = str(ruta_res)
    prop = proponer(res)
    res.pop("_ruta", None)
    p = destino_dir / f"harness-perfiles-propuestos-{sufijo}.json"
    _guardar(p, prop)
    return p


# ── AND-91: informe con/sin generación restringida, SIN modelo real ─────────────────────────────────────────────────────
def _proveedor_falso_restringido(casos: list[dict]):
    """Proveedor FALSO determinista (no mide ningún modelo): imita lo que permite cada brazo. Sin `format` puede salirse del enum de
    herramientas y producir argumentos mal formados; con `format` solo-nombres respeta el enum pero los argumentos son libres; con
    `format` con anyOf por herramienta (gramatica_args) todo lo que emite cumple el esquema. Cada 3.ª llamada «flaquea»."""
    from app.agent.loop import ModelReply
    estado = {"i": 0}

    async def chat(msgs, opts):
        caso = casos[estado["i"] % len(casos)]
        flaquea = estado["i"] % 3 == 0
        estado["i"] += 1
        fmt = opts.get("format") or {}
        item = (((fmt.get("properties") or {}).get("tool_calls") or {}).get("items") or {})
        con_args = "anyOf" in item
        nombre, args = caso["name"], dict(caso["arguments"])
        if flaquea and not con_args:
            if not fmt:
                nombre = "herramienta_inventada"           # sin gramática puede salirse del enum
            else:
                args = {}                                   # formato solo-nombres: el enum se respeta, los argumentos no
        return ModelReply(content=json.dumps({"message": "", "tool_calls": [{"name": nombre, "arguments": args}]}))
    return chat


async def informe_restriccion(esquemas: list[dict], casos: list[dict], *, repeticiones: int = 3) -> dict:
    """AND-91: compara, con el MISMO proveedor falso, tres brazos (sin_formato · formato_nombres · formato_args). Mide tasa de llamadas
    válidas (JSON + enum + validador local AND-46), herramientas fuera del enum y latencia del bucle. La latencia es la del arnés
    con proveedor falso (NO la de un modelo); calidad/razonamiento NO se mide aquí: hace falta --models con Ollama real."""
    import time

    from app.agent.coerce import validate_args
    from app.agent.loop import _structured_schema, parse_structured_rescatando
    from app.inference.backend import backend_capabilities
    nombres = [e["function"]["name"] for e in esquemas]
    params = {e["function"]["name"]: e["function"].get("parameters") or {} for e in esquemas}
    brazos = {"sin_formato": None, "formato_nombres": _structured_schema(nombres), "formato_args": _structured_schema(nombres, esquemas=esquemas)}
    out: dict = {"aviso": "proveedor FALSO: prueba la fontanería, no mide ningún modelo", "brazos": {}}
    for brazo, fmt in brazos.items():
        chat = _proveedor_falso_restringido(casos)
        validas = fuera_enum = total = 0
        t0 = time.perf_counter()
        for _ in range(repeticiones * len(casos)):
            r = await chat([], {"format": fmt} if fmt else {})
            rep = parse_structured_rescatando(r.content, set(nombres))
            total += 1
            raw = (json.loads(r.content).get("tool_calls") or [{}])[0]
            if raw.get("name") not in nombres:
                fuera_enum += 1
                continue
            llamada = rep.tool_calls[0] if rep.tool_calls else {}
            args_ll = (llamada.get("arguments") or {}) if llamada else {}
            faltan = [r for r in params.get(llamada.get("name"), {}).get("required") or [] if r not in args_ll] if llamada else ["?"]
            if llamada and not faltan and not validate_args(llamada["name"], params[llamada["name"]], args_ll):
                validas += 1                                  # la validación local SIEMPRE se aplica (AND-46)
        out["brazos"][brazo] = {"llamadas": total, "validas": validas, "tasa_validas": round(validas / total, 3) if total else None,
                                "fuera_del_enum": fuera_enum, "ms_por_llamada": round((time.perf_counter() - t0) * 1000 / max(total, 1), 3)}
    sub = esquemas[:1]                                        # el esquema se regenera al cambiar las herramientas permitidas
    enum_sub = _structured_schema([sub[0]["function"]["name"]], esquemas=sub)["properties"]["tool_calls"]["items"]
    out["regenera_al_cambiar_permitidas"] = enum_sub != brazos["formato_args"]["properties"]["tool_calls"]["items"]
    out["capacidad_ollama"] = backend_capabilities(__import__("app.inference.backend", fromlist=["OllamaBackend"]).OllamaBackend("http://127.0.0.1:1"))["constrained"]
    out["no_aplica_en_lite"] = ["GBNF/llama.cpp", "vLLM guided_json", "xgrammar/outlines"]
    return out


def informe_restriccion_md(inf: dict) -> str:
    f = ["# AND-91 · generación restringida (proveedor falso)", "", f"> {inf['aviso']}", "",
         "| brazo | llamadas | válidas | tasa | fuera del enum | ms/llamada |", "|---|---|---|---|---|---|"]
    f += [f"| {k} | {v['llamadas']} | {v['validas']} | {v['tasa_validas']} | {v['fuera_del_enum']} | {v['ms_por_llamada']} |"
          for k, v in inf["brazos"].items()]
    f += ["", f"Esquema regenerado al cambiar las herramientas permitidas: {inf['regenera_al_cambiar_permitidas']}",
          f"Capacidad del backend Ollama: {inf['capacidad_ollama']}", f"No aplica en Lite: {', '.join(inf['no_aplica_en_lite'])}"]
    return "\n".join(f)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", default="", help="modelos separados por comas (se miden uno detrás de otro)")
    ap.add_argument("--suites", default="code,tools,har05")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--tool-modes", default="native,structured")
    ap.add_argument("--temperatures", default="", help="p. ej. 0,0.7 (vacío = la del perfil del modelo)")
    ap.add_argument("--solo", default="", help="ids de tarea/caso/escenario separados por comas")
    ap.add_argument("--max-rondas", type=int, default=cb.MAX_ROUNDS)
    ap.add_argument("--ci", action="store_true", help="proveedores simulados; sale con 1 si alguna unidad falla")
    ap.add_argument("--url", default="", help="Ollama (por defecto OLLAMA_HOST o 127.0.0.1:11434)")
    ap.add_argument("--salida", default="", help="JSON de resultados (por defecto eval/results/harness-multi-<fecha>.json)")
    ap.add_argument("--nuevo", action="store_true", help="no reanudar: empieza de cero (sobrescribe la salida)")
    ap.add_argument("--proponer", default="", help="rehace la propuesta a partir de un JSON de resultados")
    ap.add_argument("--apply-proposal", default="", help="aplica una propuesta (pide confirmación; copia de seguridad)")
    ap.add_argument("--revert-proposal", default="", help="restaura la copia que dejó --apply-proposal")
    ap.add_argument("--perfiles", default="", help="config de perfiles (por defecto <datos>/model_profiles.json)")
    ap.add_argument("--monitor", action="store_true", help="TELEMETRÍA: CPU/RAM/GPU/energía por unidad + informe descriptivo")
    ap.add_argument("--intervalo", type=float, default=1.0, help="segundos entre muestras del monitor (0.5–1)")
    ap.add_argument("--powermetrics", default="auto", choices=("auto", "no"),
                    help="auto = solo si `sudo -n powermetrics` funciona sin contraseña (nunca la pide)")
    ap.add_argument("--tope-unidad", type=float, default=TOPE_UNIDAD_S,
                    help=f"segundos máximos por unidad de code/tools (por defecto {TOPE_UNIDAD_S}; 0 = sin tope): se cancela y se sigue")
    ap.add_argument("--pausa-max", type=float, default=PAUSA_MAX_S,
                    help=f"segundos máximos de pausa si la RAM o el térmico están en estado crítico (por defecto {PAUSA_MAX_S}; 0 = no pausar)")
    ap.add_argument("--informe", default="", help="rehace el informe de telemetría (.md + .json) desde un JSON de resultados")
    ap.add_argument("--recalcular-tools-v2", default="",
                    help="copia de un JSON medido con el banco tools v1 con ambigua-* puntuados con las reglas de v2 (no comparable con v1)")
    # BANCO-RAPIDO-CLASES
    ap.add_argument("--perfil", default="", choices=("", *hp.PERFILES),
                    help="rapido (≈8–10 min/modelo, 1 rep, subconjunto fijo) · estandar (≤45 min) · completo (nocturno, 3 reps)")
    ap.add_argument("--concurrencia", type=int, default=0,
                    help="peticiones a la vez al MISMO modelo en casos independientes (0 = 2–4 según la RAM con --perfil, si no 1; "
                         "nunca más que OLLAMA_NUM_PARALLEL)")
    ap.add_argument("--forzar", action="store_true", help="rehace aunque haya resultado en caché (mismo digest, bancos y parámetros)")
    ap.add_argument("--permitir-remoto", action="store_true", help="NEW-88: aceptar un Ollama que NO es este equipo (sale lo que mida)")
    ap.add_argument("--cache", default="", help="carpeta de la caché (por defecto eval/results/cache; «no» = sin caché)")
    ap.add_argument("--tope-suite", type=float, default=-1, help="segundos máximos por modelo · modo · suite (por defecto el del perfil; 0 = sin tope)")
    ap.add_argument("--num-ctx", type=int, default=0, help="num_ctx constante en todas las peticiones (0 = el del perfil del modelo)")
    ap.add_argument("--umbral-tools", type=float, default=None, help="umbral de clase «adaptado» en tools (por defecto 0.85)")
    ap.add_argument("--umbral-code", type=float, default=None, help="umbral de clase «adaptado» en code (por defecto 0.70)")
    ap.add_argument("--estimar", action="store_true", help="solo imprime la duración estimada del perfil y sale")
    ap.add_argument("--aplicar-clase", action="store_true", help="al terminar, escribe la clase medida en la ficha de cada modelo")
    ap.add_argument("--restriccion-sim", action="store_true", help="AND-91: informe con/sin generación restringida con proveedor FALSO (no mide modelos)")
    a = ap.parse_args(argv)

    if a.restriccion_sim:
        from app.agent.registry import build_registry
        reg = build_registry()
        esq = [reg.get(n).schema() for n in ("read_file", "list_dir", "find_files") if reg.get(n)]
        casos = [{"name": e["function"]["name"], "arguments": {k: "x" for k in (e["function"].get("parameters") or {}).get("required", [])}} for e in esq]
        inf = asyncio.run(informe_restriccion(esq, casos))
        print(informe_restriccion_md(inf))
        return 0

    if a.informe:
        from eval import informe_telemetria as it
        md, js = it.escribir(Path(a.informe))
        print(f"Informe: {md}\n         {js}")
        return 0

    if a.recalcular_tools_v2:
        ruta = Path(a.recalcular_tools_v2)
        nuevo = recalcular_tools_v2(json.loads(ruta.read_text(encoding="utf-8")))
        destino = ruta.with_name(ruta.stem + "-tools-v2.json")
        _guardar(destino, nuevo)
        print(f"Recalculado con el banco tools v2: {destino} (el original no se toca; no mezclar con mediciones v1)")
        return 0
    if a.revert_proposal:
        return 0 if revertir_propuesta(Path(a.revert_proposal)) else 2
    if a.apply_proposal:
        if not sys.stdin.isatty():
            print("--apply-proposal necesita confirmación interactiva (terminal): no se ha tocado nada.")
            return 2
        return 0 if aplicar_propuesta(Path(a.apply_proposal), Path(a.perfiles) if a.perfiles else ruta_perfiles()) else 2
    if a.proponer:
        ruta = Path(a.proponer)
        res = json.loads(ruta.read_text(encoding="utf-8"))
        p = escribir_propuesta(res, ruta, ruta.parent, ruta.stem.replace("harness-multi-", ""))
        print(f"Propuesta: {p}")
        return 0

    modelos = [m.strip() for m in a.models.split(",") if m.strip()]
    suites = [s.strip() for s in a.suites.split(",") if s.strip()]
    modos = [m.strip() for m in a.tool_modes.split(",") if m.strip()]
    if not modelos:
        ap.error("--models es obligatorio")
    if set(suites) - set(suites_validas()) or set(modos) - set(TOOL_MODES) or a.reps < 1:
        ap.error(f"suites válidas: {', '.join(suites_validas())} · tool-modes: {', '.join(TOOL_MODES)} · --reps ≥ 1")
    perfil = a.perfil or None
    conc = a.concurrencia if a.concurrencia > 0 else (hp.concurrencia_por_defecto((hardware() or {}).get("ram_gb")) if perfil else 1)
    if a.estimar:
        for pf in ([perfil] if perfil else list(hp.PERFILES)):
            e = hp.estimar(pf, n_modelos=len(modelos), concurrencia=conc, suites=suites, modos=modos)
            print(f"perfil {pf}: ~{e['minutos']} min por modelo · ~{e['minutos_total']} min para {len(modelos)} modelo(s) · "
                  f"{e['unidades_por_modelo']} unidades/modelo · concurrencia {e['concurrencia']} (orientativo: 8–14 B en un M-series)")
        return 0
    umbrales = {k: v for k, v in (("tools", a.umbral_tools), ("code", a.umbral_code)) if v is not None} or None
    proveedor = "simulado" if a.ci else "ollama"
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test" if a.ci else os.environ.get("ANDROMEDA_ENVIRONMENT", ""))
    base = normalizar_url(a.url or os.environ.get("OLLAMA_HOST")) if not a.ci else None
    if base and not es_local(base) and not a.permitir_remoto:
        print(AVISO_REMOTO.format(base=base))
        return 2
    if base:
        try:
            import httpx
            httpx.get(f"{base}/api/tags", timeout=3, trust_env=False).raise_for_status()
        except Exception as exc:                      # noqa: BLE001
            print(f"No responde Ollama en {base}: {exc}. Arráncalo (`ollama serve`) o usa --url / OLLAMA_HOST.")
            return 3
    sufijo = ("sim-" if a.ci else "") + time.strftime("%Y%m%d")
    salida = Path(a.salida) if a.salida else RESULTS / f"harness-multi-{sufijo}.json"
    mon = None
    if a.monitor:
        from eval.monitor import Monitor
        mon = Monitor(a.intervalo, powermetrics=a.powermetrics).iniciar()
        print(f"Monitor activo cada {mon.intervalo:g} s · powermetrics: {mon.pm_motivo}")
    try:
        res = asyncio.run(ejecutar(modelos=modelos, suites=suites, reps=a.reps, tool_modes=modos, temperaturas=_temps(a.temperatures),
                                   salida=salida, proveedor=proveedor, base=base, solo=set(a.solo.split(",")) if a.solo else None,
                                   max_rondas=a.max_rondas, nuevo=a.nuevo, monitor=mon, tope_unidad_s=a.tope_unidad or None,
                                   salud=None if a.ci or a.pausa_max <= 0 else salud_por_defecto(mon), pausa_max_s=a.pausa_max,
                                   perfil=perfil, concurrencia=conc, forzar=a.forzar, umbrales=umbrales, num_ctx=a.num_ctx or None,
                                   cache_dir=None if a.ci or a.cache == "no" else (Path(a.cache) if a.cache else RESULTS / "cache"),
                                   tope_suite_s=None if a.tope_suite < 0 else (a.tope_suite or 0)))
    except NoReanudable as exc:
        print(str(exc))
        return 2
    finally:
        if mon is not None:
            mon.parar()
    md = informe_md(res)
    salida.with_suffix(".md").write_text(md, encoding="utf-8")
    prop = escribir_propuesta(res, salida, salida.parent, sufijo)
    print(md)
    print(f"Resultados: {salida}\nPropuesta : {prop}")
    if mon is not None:
        res.setdefault("telemetria", {})["monitor"] = mon.info()
        _guardar(salida, res)
        from eval import informe_telemetria as it
        tmd, tjs = it.escribir(salida)
        print(f"Telemetría: {tmd}\n            {tjs}")
    if a.aplicar_clase:
        print("Clases escritas en las fichas: " + (", ".join(aplicar_clases(res, Path(a.perfiles) if a.perfiles else ruta_perfiles())) or "ninguna"))
    if a.ci and not all(u["exito"] for u in res["unidades"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
