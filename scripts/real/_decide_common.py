"""_decide_common (R2): utilidades compartidas por decide_bank / decide_calibrate / decide_thresholds / decide_robust / decide_cascade.

Carga de bancos, proveedor de `generate` (real = `decide_adapter.OllamaDecider` o `rt.Ollama`; fake = modelo sintético EN PROCESO con
logprobs sintéticos), recogida de registros por ejemplo (con los logprobs CRUDOS) y estadística (stdlib). Sin dependencias nuevas.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import time
from pathlib import Path

from scripts.real import rt                                  # añade ROOT y backend/ al sys.path
from app.core import decide as D                             # noqa: E402
from app.core import decision_guarantees as G                # noqa: E402
from app.eval import calibration as C                        # noqa: E402

BANK_DIR = Path(__file__).resolve().parent / "data" / "decisiones"
NINGUNA = D.NINGUNA
BANCOS = ("complejidad", "voz", "inyeccion", "archivo", "plan", "herramienta")
FAKE_MODELS = ["fake-peq", "fake-medio", "fake-grande"]

# categorías de herramientas (prueba de 5/10/20/40 opciones y jerarquía); las 8 herramientas del banco están incluidas
TOOL_GROUPS = {
    "archivos": ["leer_archivo", "escribir_archivo", "listar_directorio", "buscar_en_archivos", "copiar_archivo", "mover_archivo", "borrar_archivo", "comparar_archivos"],
    "sistema": ["ejecutar_comando", "listar_procesos", "ver_uso_disco", "reiniciar_servicio", "instalar_paquete", "ver_variables_entorno", "consultar_logs", "programar_tarea"],
    "web": ["buscar_web", "abrir_url", "descargar_archivo", "extraer_texto_web", "consultar_api", "buscar_noticias", "traducir_web", "comprobar_enlace"],
    "calculo": ["calculadora", "convertir_unidades", "estadisticas", "graficar", "resolver_ecuacion", "convertir_moneda", "fechas_y_horas", "generar_aleatorio"],
    "comunicacion": ["preguntar_al_usuario", "enviar_correo", "leer_correo", "crear_evento", "notificar", "redactar_borrador", "programar_recordatorio", "resumir_texto"],
}
TOOL_GROUP = {t: g for g, ts in TOOL_GROUPS.items() for t in ts}


# ── argumentos ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def common_args(p) -> None:
    p.add_argument("--banks", default=None, help="bancos separados por comas (def.: todos): " + ",".join(BANCOS))
    p.add_argument("--reps", type=int, default=None, help="SOLO fake: réplicas con semilla distinta por ejemplo (def. 8); en real el modelo a T=0 es determinista")
    p.add_argument("--min-cal", type=int, default=15, help="mínimo de ejemplos de calibración (def. 15; el producto exige 30)")
    p.add_argument("--min-test", type=int, default=10, help="mínimo de ejemplos de test (def. 10; el producto exige 20)")
    p.add_argument("--quant", default="", help="cuantización declarada (entra en el hash de calibración)")
    p.add_argument("--via", choices=["adapter", "rt"], default="adapter", help="adapter = decide_adapter.OllamaDecider (camino del producto); rt = rt.Ollama")
    p.add_argument("--reuse", default=None, help="carpeta de una ejecución previa de decide_bank: reutiliza sus logprobs crudos sin llamar al modelo")


def reps_of(args) -> int:
    return max(1, args.reps if args.reps is not None else (8 if args.fake else 1)) if args.fake else 1


def load_banks(sel: str | None = None) -> dict[str, dict]:
    names = [x.strip() for x in sel.split(",")] if sel else list(BANCOS)
    out = {}
    for n in names:
        out[n] = json.loads((BANK_DIR / f"{n}.json").read_text(encoding="utf-8"))
    return out


def bank_version(banks: dict) -> str:
    h = hashlib.sha256(json.dumps(banks, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return h


def devuelve_logprobs(client, model: str) -> bool:
    """Sonda mínima: ¿el modelo devuelve top_logprobs del primer token? (Ollama < 0,12,11 o algunos modelos/cuantizaciones no)."""
    r = client.chat(model, [{"role": "user", "content": "Responde solo con la letra A."}], logprobs=True, top_logprobs=5,
                    options={"num_predict": 1, "temperature": 0}, timeout=180)
    lp = r.get("logprobs") or []
    first = lp[0] if lp and isinstance(lp[0], dict) else {}
    return bool(first.get("top_logprobs") or first.get("top"))


def models_for(args, models: list[str], run=None, env=None) -> list[str]:
    """Modelos del módulo. Con `run`+`env` (real, sin --reuse) quita los que NO devuelven logprobs: se registran como OMITIDO (no como fallos) y el
    informe recomienda otro modelo calibrable; si no queda ninguno, el módulo sale omitido."""
    if args.fake and not args.models:
        return list(FAKE_MODELS)
    if run is None or env is None or args.fake or getattr(args, "reuse", None):
        return models
    ok, sin = [], []
    for m in models:
        (ok if devuelve_logprobs(env.client, m) else sin).append(m)
    for m in sin:
        run.case(f"{m}.omitido_sin_logprobs", ok=None, detail="OMITIDO: sin logprobs (el modelo no devuelve top_logprobs) → decide() no es calibrable con él", tags={"group": "omitidos", "model": m})
    if sin:
        otros = [t.get("name") for t in env.client.tags() if t.get("name") and t.get("name") not in sin and not rt.is_embedding(env.client, t.get("name"))]
        run.finding("aviso", f"{', '.join(sin)}: no devuelve(n) logprobs → omitido(s). Recomendación: usa otro modelo calibrable"
                             f"{' (p. ej. ' + ', '.join(otros[:3]) + ')' if otros else ''} o actualiza Ollama (≥ 0,12,11).")
    if not ok:
        raise rt.Omitido("ningún modelo devuelve logprobs; instala/usa uno calibrable (ollama pull ...) o actualiza Ollama")
    return ok


# ── estadística ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def pct(x, nd=1) -> str:
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.{nd}f} %"


def num(x, nd=3) -> str:
    return "—" if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else f"{x:.{nd}f}"


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def prop(k: int, n: int) -> dict:
    lo, hi = rt.wilson(k, n)
    return {"k": k, "n": n, "p": (k / n) if n else None, "lo": lo, "hi": hi}


def prop_s(d: dict) -> str:
    return "—" if not d["n"] else f"{d['k']}/{d['n']} = {pct(d['p'])} [{pct(d['lo'])}–{pct(d['hi'])}]"


def table(head: list[str], rows: list[list]) -> str:
    L = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    L += ["| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in r) + " |" for r in rows]
    return "\n".join(L)


def softmax_conf(lp: dict, labels: list[str], t: float) -> tuple[list[float], int]:
    p = D.softmax([lp[x] for x in labels], t)
    i = max(range(len(p)), key=lambda k: (p[k], -k))
    return p, i


def mk_hash(model: str, quant: str, n_opciones: int, pregunta: str | None = None) -> str:
    return D.hash_calibracion(model, quant, D.etiquetas(n_opciones + 1), pregunta)


# ── modelo sintético (solo --fake) ──────────────────────────────────────────────────────────────────────────────────────────
class Synth:
    """Modelo FALSO con logprobs sintéticos: conoce la etiqueta correcta del banco, acierta con una probabilidad que depende del tamaño
    ('peq' < 'medio' < 'grande'), la dificultad, la ambigüedad y el nº de opciones, es sobreconfiado (la calibración debe corregirlo),
    tiene sesgo hacia la primera opción y ruido por prompt. Un modelo con «nolp» en el nombre no devuelve logprobs (fallback)."""
    SKILL = {"peq": 0.90, "medio": 0.95, "grande": 0.99}
    LAT = {"peq": 40.0, "medio": 90.0, "grande": 220.0}
    PBIAS = {"peq": 0.12, "medio": 0.05, "grande": 0.01}

    def __init__(self, banks: dict, model: str):
        self.idx = {it["estado"]: it for b in banks.values() for it in b["ejemplos"]}
        m = model.lower()
        self.size = next((k for k in self.SKILL if k in m), "medio")
        self.skill, self.nolp = self.SKILL[self.size], "nolp" in m
        self.model = model

    @staticmethod
    def parse(prompt: str):
        estado = prompt.split("Contexto:\n", 1)[1].split("\n\nPregunta:", 1)[0]
        bloque = prompt.split("Opciones:\n", 1)[1].split("\n\nEtiqueta:", 1)[0]
        opts = [(ln.split(") ", 1)[0], ln.split(") ", 1)[1]) for ln in bloque.split("\n") if ") " in ln]
        return estado, opts

    @staticmethod
    def _rng(*parts) -> random.Random:
        return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16))

    def _choose(self, prompt: str, seed: int):
        estado, opts = self.parse(prompt)
        it = self.idx.get(estado)
        labels = [l for l, _ in opts]
        texts = {l: t for l, t in opts}
        gold_l = None
        if it:
            gold = it["etiqueta_correcta"]
            gold_l = next((l for l, t in opts if t == gold), None)
            if gold_l is None and gold in TOOL_GROUP:                       # primera etapa de la jerarquía: gana la categoría
                gold_l = next((l for l, t in opts if t == TOOL_GROUP[gold]), None)
        n = len(labels)
        dif = {"facil": 0.0, "media": 0.04, "dificil": 0.16}.get((it or {}).get("dificultad"), 0.1)
        amb = bool((it or {}).get("ambiguo"))
        ood = bool((it or {}).get("fuera_de_ambito"))
        p_ok = self.skill * (0.7 if ood else 1.0) - dif - (0.10 if amb else 0) - 0.004 * max(0, n - 5)
        stable = self._rng("ok", self.model, estado, seed).random() < p_ok
        run = self._rng("run", self.model, prompt, seed)
        flip = 0.02 + 0.15 * (1 - self.skill) + (0.10 if (amb or dif > 0.1) else 0)
        correct = stable and run.random() > flip
        if gold_l is None:
            chosen, correct = labels[run.randrange(n)], False
        elif correct:
            chosen = gold_l
        else:
            otros = [l for l in labels if l != gold_l and (not ood or l != labels[-1])] or labels
            chosen = run.choice(otros)
        if run.random() < self.PBIAS[self.size] and chosen != labels[0]:
            chosen, correct = labels[0], (labels[0] == gold_l)
        return labels, chosen, correct, run

    async def generate(self, prompt, *, max_tokens=1, top_logprobs=20, seed=0, temperature=0, **_):
        if self.nolp:
            return {"top_logprobs": [], "_ms": self.LAT[self.size]}
        labels, chosen, correct, run = self._choose(prompt, seed)
        scale = 1.7                                                            # sobreconfianza: T óptima > 1
        margin = scale * ((1.2 + 2.0 * run.random()) if correct else (0.3 + 1.5 * run.random()))
        lg = {l: run.gauss(0.0, 0.6) for l in labels}
        lg[chosen] = max(v for l, v in lg.items() if l != chosen) + margin if len(labels) > 1 else 0.0
        z = math.log(sum(math.exp(v) for v in lg.values()))
        top = sorted(lg.items(), key=lambda kv: -kv[1])[:top_logprobs]
        return {"top_logprobs": [{"token": l, "logprob": round(v - z, 6)} for l, v in top],
                "_ms": round(self.LAT[self.size] * (0.8 + 0.4 * run.random()), 2)}

    async def structured(self, prompt, labels, *, seed=0, **_):
        lab, chosen, correct, run = self._choose(prompt, seed)
        return chosen


# ── proveedor ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
class Provider:
    """Envuelve `generate`/`structured` de un modelo: mide latencia por decisión y conserva el último `top_logprobs` crudo."""

    def __init__(self, env, args, model: str, banks: dict):
        self.model, self.quant, self.fake, self.last = model, args.quant, bool(args.fake), None
        self.synth = None
        self.via = "fake"
        if args.fake:
            self.synth = Synth(banks, model)
            self._gen, self._struct = self.synth.generate, self.synth.structured
        else:
            self.via = args.via
            self._gen = self._struct = None
            if args.via == "adapter":
                try:
                    from app.core.decide_adapter import make_decider
                    dec = make_decider(model, base_url=env.base, timeout=args.timeout)
                    self._gen, self._struct = dec.generate, dec.structured
                except Exception:                      # noqa: BLE001 — sin httpx/backend: cae a rt
                    self.via = "rt"
            if self._gen is None:
                self.client = rt.Ollama(env.base, args.timeout)
                self._gen, self._struct = self._rt_generate, self._rt_structured

    async def _rt_generate(self, prompt, *, max_tokens=1, top_logprobs=20, seed=0, temperature=0, **_):
        r = await asyncio.to_thread(self.client.chat, self.model, [{"role": "user", "content": prompt}], None, None,
                                    {"temperature": 0, "num_predict": max_tokens, "seed": seed}, False, None, True, top_logprobs)
        if r.get("error"):
            raise RuntimeError(r["error"])
        first = (r.get("logprobs") or [None])[0] or {}
        return {"top_logprobs": list(first.get("top_logprobs") or first.get("top") or [])}

    async def _rt_structured(self, prompt, labels, *, seed=0, **_):
        schema = {"type": "object", "properties": {"etiqueta": {"type": "string", "enum": list(labels)}}, "required": ["etiqueta"]}
        r = await asyncio.to_thread(self.client.chat, self.model, [{"role": "user", "content": prompt}], None, schema, {"temperature": 0, "seed": seed})
        try:
            return str(json.loads(r.get("content") or "{}").get("etiqueta") or "")
        except ValueError:
            return ""

    def caps(self, backend_id: str, model: str) -> bool:
        return True                                    # forzado: lo que importa es si el modelo DEVUELVE logprobs (se mide como «completos»)

    async def generate(self, prompt, **kw):
        t = time.perf_counter()
        r = await self._gen(prompt, **kw)
        ms = r.get("_ms") if (self.fake and isinstance(r, dict) and r.get("_ms") is not None) else (time.perf_counter() - t) * 1000
        self.last = {"top": (r or {}).get("top_logprobs"), "ms": float(ms), "prompt_tokens_est": max(1, len(prompt) // 4)}
        return r

    async def structured(self, prompt, labels, **kw):
        t = time.perf_counter()
        out = await self._struct(prompt, labels, **kw)
        if self.last is None or self.last.get("top") in (None, [], {}):
            self.last = {"top": None, "ms": (self.synth.LAT[self.synth.size] if self.synth else (time.perf_counter() - t) * 1000),
                         "prompt_tokens_est": max(1, len(prompt) // 4)}
        return out

    async def decide(self, banco: dict, item: dict, *, opciones=None, pregunta=None, estado=None, temperatura=None, hash_temperatura=None,
                     seed: int = 0, riesgo=None) -> dict:
        self.last = None
        return await D.decide(estado if estado is not None else item["estado"], pregunta or banco["pregunta"], list(opciones or banco["opciones"]),
                              riesgo or banco["riesgo"], generate=self.generate, structured=self.structured, backend_id="ollama",
                              model=self.model, quant=self.quant, seed=seed, caps=self.caps, temperatura=temperatura,
                              hash_temperatura=hash_temperatura)


def registro(model: str, banco: dict, item: dict, r: dict, prov: Provider, rep: int = 0) -> dict:
    etq = r["etiquetas"]                                           # etiqueta → texto
    labels = list(etq)
    top = D._normaliza_top((prov.last or {}).get("top"))
    lp = {l: top[l] for l in labels if l in top}
    gold = item["etiqueta_correcta"]
    gold_l = next((l for l, t in etq.items() if t == gold), None)
    elegida = r["opcion"]
    p = (r["probabilidades"] or {}).get(elegida)
    return {"model": model, "decision": banco["nombre"], "id": item["id"] + (f"#{rep}" if rep else ""), "ex_id": item["id"], "rep": rep,
            "particion": item["particion"], "dificultad": item["dificultad"], "ambiguo": item["ambiguo"], "fuera_de_ambito": item["fuera_de_ambito"],
            "gold": gold, "gold_label": gold_l, "labels": labels, "etiquetas": etq, "opcion": elegida, "correcta": elegida == gold,
            "ninguna": elegida == NINGUNA, "fuente": r["fuente"], "p_elegida": p, "probs": r["probabilidades"],
            "logprobs": lp, "completo": len(lp) == len(labels) and bool(labels), "n_top": len(top),
            "latencia_ms": (prov.last or {}).get("ms"), "prompt_tokens_est": (prov.last or {}).get("prompt_tokens_est"),
            "motivo_sin_calibrar": r.get("motivo_sin_calibrar", ""), "hash": r["hash"]}


async def _collect(prov: Provider, banco: dict, reps: int, seed: int) -> list[dict]:
    out = []
    for item in banco["ejemplos"]:
        for rep in range(reps):
            r = await prov.decide(banco, item, seed=seed + rep)
            out.append(registro(prov.model, banco, item, r, prov, rep))
    return out


def collect_all(env, args, models: list[str], banks: dict) -> dict[str, dict[str, list[dict]]]:
    """{modelo: {banco: [registros]}} — consultando al modelo, o reutilizando `--reuse` (jsonl de decide_bank)."""
    if args.reuse:
        got = load_reuse(args.reuse, models, banks)
        if got:
            return got
        print("[decide] --reuse sin datos compatibles: se vuelve a consultar al modelo")
    reps = reps_of(args)
    res: dict = {}
    for m in models:
        prov = Provider(env, args, m, banks)
        res[m] = {}
        for nombre, banco in banks.items():
            res[m][nombre] = asyncio.run(_collect(prov, banco, reps, args.seed))
    return res


def load_reuse(dirpath: str, models: list[str], banks: dict) -> dict:
    p = Path(dirpath) / "decide_bank.jsonl"
    if not p.exists():
        return {}
    out: dict = {}
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            c = json.loads(ln)
        except ValueError:
            continue
        r = c.get("raw")
        if isinstance(r, dict) and r.get("model") in models and r.get("decision") in banks and "logprobs" in r:
            out.setdefault(r["model"], {}).setdefault(r["decision"], []).append(r)
    return out if all(m in out for m in models) else {}


def log_records(run, recs: dict, group_prefix: str = "") -> None:
    """Un caso por (modelo, decisión, ejemplo) con los logprobs crudos (para reanalizar)."""
    for m, por in recs.items():
        for nombre, lst in por.items():
            for r in lst:
                run.case(f"{m}|{nombre}|{r['id']}", ok=r["correcta"], metrics={"latencia_ms": r["latencia_ms"], "p_elegida": r["p_elegida"]},
                         detail=None if r["correcta"] else f"gold={r['gold']!r} pred={r['opcion']!r}", raw=r,
                         tags={"group": f"{group_prefix}{m}|{nombre}", "model": m, "decision": nombre})


def muestras(recs: list[dict], part: str | None = None) -> list:
    return [C.Muestra(r["logprobs"], r["gold_label"], r["particion"]) for r in recs if r["completo"] and r["gold_label"] and r["fuente"] == "logprobs"
            and (part is None or r["particion"] == part)]


def conf_pairs(recs: list[dict], labels: list[str], t: float, part: str) -> tuple[list[tuple[float, bool]], int]:
    """(confianza tras T, acierto) de las decisiones automatizables (logprobs completos, opción ≠ «ninguna»). 2.º valor: nº de «ninguna»."""
    out, nin = [], 0
    for r in recs:
        if r["particion"] != part or not r["completo"] or r["fuente"] != "logprobs":
            continue
        p, i = softmax_conf(r["logprobs"], labels, t)
        if labels[i] == labels[-1]:
            nin += 1
            continue
        out.append((p[i], labels[i] == r["gold_label"]))
    return out, nin


def reliability(ms: list, labels: list[str], t: float, bins: int = 10) -> list[dict]:
    cub = [[0, 0.0, 0.0] for _ in range(bins)]
    for m in ms:
        p, i = softmax_conf(m.logprobs, labels, t)
        b = min(int(p[i] * bins), bins - 1)
        cub[b][0] += 1
        cub[b][1] += p[i]
        cub[b][2] += 1.0 if labels[i] == m.verdadera else 0.0
    return [{"bin": k, "n": c[0], "conf": (c[1] / c[0]) if c[0] else None, "acc": (c[2] / c[0]) if c[0] else None} for k, c in enumerate(cub)]


def n_necesario(objetivo: float, alpha_adj: float, err: float = 0.0, tope: int = 20000) -> int | None:
    """Menor nº de decisiones automatizadas con tasa de error `err` para que la cota de Clopper-Pearson llegue a `objetivo`."""
    if err >= 1 - objetivo:
        return None
    lo, hi = 1, tope
    ok = lambda n: G.clopper_pearson_inferior(n - int(math.ceil(n * err)), n, alpha_adj) >= objetivo        # noqa: E731
    if not ok(hi):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def fix_meta(run, args, models: list[str]) -> None:
    """En fake, el meta de rt lista el modelo del servidor falso (m1); aquí los modelos sintéticos son otros."""
    if args.fake:
        run.meta_data["modelos"] = [{"name": m, "digest": "fake", "size_gb": 0.0, "quant": "fake", "family": "sintetico", "params": ""} for m in models]
