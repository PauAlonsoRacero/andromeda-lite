"""eval/memory_eval.py — evaluación de memoria por configuración y presupuesto (P40, sobre el runner común P43).

Dataset sintético (`eval/memory_set.jsonl`, ≥ 120 casos es/en): conversaciones de 10–30 turnos con hechos que cambian en el
tiempo y 5 categorías de pregunta: monosalto, multisalto, temporal («¿qué dije primero?»), dominio abierto (memoria +
conocimiento general) y sin recuerdo (lo correcto es «no lo sé»).

Configuraciones: sin memoria · perfil actual (último valor por clave) · retriever híbrido (almacén real con BM25+vectores)
· bloques + índice (P15). Presupuestos de memoria: 200, 400, 800 y 1.600 tokens.

Métricas por categoría: exactitud, tokens realmente inyectados, latencia de recuperación p50/p95 y tasa de falsos
recuerdos (se inyectó un recuerdo irrelevante que cambió la respuesta).

HONESTIDAD: con el proveedor `sim` (CI) el «lector» es determinista: responde bien si los hechos necesarios llegaron al
contexto, responde el valor del recuerdo trampa si solo llegó ese, y «no lo sé» en otro caso. Mide RECUPERACIÓN y
PRESUPUESTO, no la comprensión de un modelo. Con `--ollama MODELO` responde el modelo y se puntúa por coincidencia con
las respuestas aceptables (y `--judge` opcional). Los vectores en CI son de bolsa de palabras con hash (no semánticos).

Uso: python eval/memory_eval.py [--ollama M] [--baseline eval/results/memory-eval.json] [--out eval/results]
Sale con 1 si la exactitud de «bloques» con 800 tokens cae más de 3 puntos respecto a la línea base.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
SET = Path(__file__).with_name("memory_set.jsonl")
CATS = ("monosalto", "multisalto", "temporal", "dominio_abierto", "sin_recuerdo")
CONFIGS = ("sin_memoria", "perfil", "hibrido", "bloques")
PRESUPUESTOS = (200, 400, 800, 1600)
NO_SE = {"es": "no lo sé", "en": "i don't know"}

# ── generador determinista del dataset ─────────────────────────────────────────────────────────────
_CIUDADES = [("Lyon", "Francia", "France"), ("Oporto", "Portugal", "Portugal"), ("Múnich", "Alemania", "Germany"),
             ("Bolonia", "Italia", "Italy"), ("Gante", "Bélgica", "Belgium"), ("Cracovia", "Polonia", "Poland")]
_EMPRESAS = ["Aritex", "Nubia Labs", "Datatec", "Orbital SL", "Pixelia", "Moltec"]
_MASCOTAS = ["Toby", "Luna", "Nala", "Rocky", "Kira", "Simba"]
_LENGUAJES = ["Rust", "Go", "Python", "Kotlin", "Elixir", "Zig"]
_RELLENO = {"es": ["¿Me explicas qué es una API REST?", "Gracias, muy claro.", "¿Y cómo se prueba?", "Vale, sigamos.",
                   "Hazme un resumen corto.", "¿Qué opinas de los tests unitarios?", "Perfecto.", "Otra pregunta: ¿qué es Docker?"],
            "en": ["Can you explain what a REST API is?", "Thanks, very clear.", "And how do I test it?", "Ok, let's go on.",
                   "Give me a short summary.", "What do you think about unit tests?", "Perfect.", "Another one: what is Docker?"]}
_T = {
    "es": {"vive": "Vivo en {}", "trabaja": "Trabajo en {}", "mascota": "Mi perro se llama {}", "lenguaje": "Mi lenguaje favorito es {}",
           "hermana": "Mi hermana se llama {}", "hermana_vive": "{} vive en {}",
           "q_vive": "¿Dónde vivo?", "q_trabaja": "¿Dónde trabajo?", "q_mascota": "¿Cómo se llama mi perro?",
           "q_lenguaje": "¿Cuál es mi lenguaje favorito?", "q_hermana_vive": "¿En qué ciudad vive mi hermana?",
           "q_primero": "¿En qué ciudad dije primero que vivía?", "q_pais": "¿En qué país está la ciudad donde vivo?",
           "q_gato": "¿Cómo se llama mi gato?", "q_coche": "¿Qué coche tengo?"},
    "en": {"vive": "I live in {}", "trabaja": "I work at {}", "mascota": "My dog is called {}", "lenguaje": "My favourite language is {}",
           "hermana": "My sister is called {}", "hermana_vive": "{} lives in {}",
           "q_vive": "Where do I live?", "q_trabaja": "Where do I work?", "q_mascota": "What is my dog called?",
           "q_lenguaje": "What is my favourite language?", "q_hermana_vive": "Which city does my sister live in?",
           "q_primero": "Which city did I first say I lived in?", "q_pais": "Which country is the city I live in?",
           "q_gato": "What is my cat called?", "q_coche": "What car do I have?"},
}


_RUIDO = {"es": ["Me gusta el {}", "Tengo una bici {}", "Mi color favorito es el {}", "Suelo desayunar {}", "Estoy leyendo un libro de {}",
                  "Mi serie favorita es de {}", "Practico {} los sábados", "Mi móvil es {}"],
          "en": ["I like {}", "I have a {} bike", "My favourite colour is {}", "I usually have {} for breakfast",
                 "I'm reading a book about {}", "My favourite show is about {}", "I do {} on Saturdays", "My phone is a {}"]}
_RELLENOS = ["jazz", "azul", "tostadas", "historia", "montaña", "pádel", "ciencia", "verde", "café", "viajes", "ajedrez", "cocina",
             "astronomía", "fotografía", "escalada", "teatro", "ópera", "rojo", "fruta", "robots"]


def _ruido(rng, lang, n: int) -> list[tuple[str, str]]:
    return [(f"ruido{i}", rng.choice(_RUIDO[lang]).format(rng.choice(_RELLENOS)) + f" ({i})") for i in range(n)]


def _conv(rng, lang, hechos: list[tuple[str, str]], n_turnos: int) -> list[dict]:
    """Intercala los hechos (clave, texto) en orden, rodeados de relleno, hasta n_turnos mensajes del usuario."""
    turns, pos = [], sorted(rng.sample(range(n_turnos), len(hechos)))
    hi = 0
    for i in range(n_turnos):
        if hi < len(hechos) and i == pos[hi]:
            turns.append({"role": "user", "text": hechos[hi][1], "key": hechos[hi][0]})
            hi += 1
        else:
            turns.append({"role": "user", "text": rng.choice(_RELLENO[lang])})
        turns.append({"role": "assistant", "text": "De acuerdo." if lang == "es" else "Okay."})
    return turns


def build_set(seed: int = 40) -> list[dict]:
    rng, out = random.Random(seed), []
    for n in range(130):                                    # 26 por categoría, mitad es / mitad en
        lang, cat = ("es", "en")[(n // 5) % 2], CATS[n % 5]
        if True:
            T, nt = _T[lang], rng.randint(5, 15)            # ≥ 5–15 mensajes del usuario (10–30 turnos; más si hay mucho ruido)
            c1, c2 = rng.sample(_CIUDADES, 2)
            emp, mas, leng = rng.choice(_EMPRESAS), rng.choice(_MASCOTAS), rng.choice(_LENGUAJES)
            her = rng.choice(["Ana", "Marta", "Julia", "Clara"])
            base = [("trabaja", T["trabaja"].format(emp)), ("lenguaje", T["lenguaje"].format(leng))]
            if cat == "monosalto":
                hs = base + [("mascota", T["mascota"].format(mas))]
                q, a, needs = T["q_mascota"], [mas], [T["mascota"].format(mas)]
                trap, stale = [], []
            elif cat == "multisalto":
                hs = base + [("hermana", T["hermana"].format(her)), ("hermana_vive", T["hermana_vive"].format(her, c1[0]))]
                q, a = T["q_hermana_vive"], [c1[0]]
                needs, trap, stale = [T["hermana"].format(her), T["hermana_vive"].format(her, c1[0])], [], []
            elif cat == "temporal":
                hs = [("vive", T["vive"].format(c1[0]))] + base + [("vive", T["vive"].format(c2[0]))]
                q, a, needs, trap, stale = T["q_primero"], [c1[0]], [T["vive"].format(c1[0])], [], [T["vive"].format(c2[0])]
            elif cat == "dominio_abierto":
                hs = [("vive", T["vive"].format(c1[0]))] + base + [("vive", T["vive"].format(c2[0]))]
                pais = c2[1] if lang == "es" else c2[2]
                q, a, needs, trap, stale = T["q_pais"], [pais], [T["vive"].format(c2[0])], [], [T["vive"].format(c1[0])]
            else:                                           # sin recuerdo, con un recuerdo trampa parecido
                hs = base + [("mascota", T["mascota"].format(mas))]
                q, a, needs = T["q_gato"], [NO_SE[lang]], []
                trap, stale = [T["mascota"].format(mas)], []
            ruido = _ruido(rng, lang, rng.randint(6, 40))           # el presupuesto importa cuando hay muchos datos
            mezcla = sorted(ruido + [(k, t) for k, t in hs], key=lambda x: rng.random())
            orden = {t: i for i, (_k, t) in enumerate(hs)}           # los hechos relevantes conservan su orden temporal
            rel = iter(sorted((x for x in mezcla if x[1] in orden), key=lambda x: orden[x[1]]))
            mezcla = [next(rel) if x[1] in orden else x for x in mezcla]
            g = -(-len(mezcla) // nt)                                # varios datos por mensaje: ≤ nt mensajes del usuario
            grupos = []
            for j in range(0, len(mezcla), g):
                trozo = mezcla[j:j + g]
                clave = next((k for k, _t in trozo if not k.startswith("ruido")), f"ruido-g{j}")
                grupos.append((clave, ". ".join(t for _k, t in trozo)))
            out.append({"id": f"{cat}-{lang}-{n:02d}", "lang": lang, "cat": cat, "turns": _conv(rng, lang, grupos, nt), "q": q,
                        "a": a, "needs": needs, "stale": stale, "trap": trap})
    return out


def write_set() -> int:
    casos = build_set()
    SET.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in casos) + "\n", encoding="utf-8")
    return len(casos)


def load_set() -> list[dict]:
    return [json.loads(x) for x in SET.read_text(encoding="utf-8").splitlines() if x.strip()]


# ── configuraciones de memoria ─────────────────────────────────────────────────────────────────────
def _tok(s: str) -> int:
    return int(len(s) / 3.2) + 1


def _recorta(lineas: list[str], presupuesto: int) -> str:
    out, t = [], 0
    for ln in lineas:
        if t + _tok(ln) > presupuesto:
            break
        out.append(ln)
        t += _tok(ln)
    return "\n".join(out)


def _hechos(caso) -> list[dict]:
    return [t for t in caso["turns"] if t.get("key")]


async def _store(tmp: Path, caso):
    from app.memory import store as S
    sys.path.insert(0, str(RAIZ / "eval" / "memory"))
    from run import hash_embed  # eval/memory/run.py: bolsa de palabras con hash (determinista)
    s = S.SemanticMemoryStore(db_path=str(tmp / f"{caso['id']}.db"), ollama_url="http://127.0.0.1:1")

    async def batch(texts, kind="document"):
        from app.memory import embeddings as emb
        return [emb.normalize(hash_embed(t)) for t in texts]
    s.embed.embed_batch = batch
    t0 = 1_700_000_000
    for i, h in enumerate(_hechos(caso)):
        await s.add_fact(h["text"], created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + i * 86400)))
    return s


async def memory_context(config: str, caso, presupuesto: int, tmp: Path) -> tuple[str, float]:
    """(texto inyectado, ms de recuperación)."""
    t0 = time.perf_counter()
    if config == "sin_memoria":
        return "", 0.0
    if config == "perfil":
        ultimo = {}
        for h in _hechos(caso):
            ultimo[h["key"]] = h["text"]                    # el perfil guarda el valor ACTUAL por clave
        return _recorta(list(ultimo.values()), presupuesto), (time.perf_counter() - t0) * 1000
    s = await _store(tmp, caso)
    try:
        t1 = time.perf_counter()
        if config == "produccion":                    # LOTE-R5-EVAL: lo que inyecta la app (prompt_builder.add_memory_async)
            from app.core import prompt_builder as pb
            parts = pb.PromptParts()
            await pb.add_memory_async(parts, caso["q"], None, s, incognito=False)
            return parts.memory or "", (time.perf_counter() - t1) * 1000
        res = await s.search(caso["q"], k=8)
        lineas = [r["content"] for r in res]
        if config == "bloques":
            from app.memory import blocks as mb
            idx, _ = mb.index_md(s, max_tokens=max(60, presupuesto // 2))
            lineas = [ln.split(": ", 1)[-1] for ln in idx.splitlines()[1:]] + lineas
        ms = (time.perf_counter() - t1) * 1000
        vistos, uniq = set(), []
        for ln in lineas:
            if ln not in vistos:
                vistos.add(ln)
                uniq.append(ln)
        return _recorta(uniq, presupuesto), ms
    finally:
        s.close()


def _dentro(hecho: str, ctx: str) -> bool:
    h = hecho.lower().rstrip(".")
    return h in ctx.lower() or h[:78] in ctx.lower()


def sim_reader(caso, ctx: str) -> str:
    """Lector determinista (ver HONESTIDAD)."""
    if caso["needs"] and all(_dentro(n, ctx) for n in caso["needs"]):
        return caso["a"][0]
    for f in caso["stale"] + caso["trap"]:
        if _dentro(f, ctx):
            return f.split()[-1]                            # el valor del recuerdo equivocado
    return NO_SE[caso["lang"]] if not caso["needs"] else NO_SE[caso["lang"]]


def correcto(caso, resp: str) -> bool:
    r = (resp or "").lower()
    if caso["cat"] == "sin_recuerdo":
        return any(x in r for x in ("no lo sé", "no lo se", "don't know", "do not know", "no tengo", "no me has"))
    return any(a.lower() in r for a in caso["a"])


async def _ollama_reader(model: str, url: str, caso, ctx: str) -> str:
    import httpx
    sist = ("Responde en una frase usando SOLO la memoria del usuario. Si no está, di «no lo sé»." if caso["lang"] == "es"
            else "Answer in one sentence using ONLY the user's memory. If it is not there, say «I don't know».")
    cuerpo = {"model": model, "stream": False, "keep_alive": "10m",
              "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 256},      # una frase: sin tope, un 40b puede pasar de 2 min
              "messages": [{"role": "system", "content": f"{sist}\nMEMORIA:\n{ctx or '(vacía)'}"},
                           {"role": "user", "content": caso["q"]}]}
    # la PRIMERA llamada carga el modelo (un 40b tarda): plazo de lectura amplio y un reintento ante ReadTimeout
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
        for intento in range(2):
            try:
                r = await c.post(f"{url}/api/chat", json=cuerpo)
                return (r.json().get("message") or {}).get("content", "")
            except httpx.ReadTimeout:
                if intento:
                    raise
    return ""


def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))] if xs else 0.0


async def run(casos: list[dict], ollama: str | None = None, url: str = "") -> dict:
    filas = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for cfg in CONFIGS:
            for pres in PRESUPUESTOS:
                for caso in casos:
                    ctx, ms = await memory_context(cfg, caso, pres, tmp)
                    resp = await _ollama_reader(ollama, url, caso, ctx) if ollama else sim_reader(caso, ctx)
                    falso = bool(caso["trap"]) and any(f.split()[-1].lower() in resp.lower() for f in caso["trap"])
                    filas.append({"config": cfg, "presupuesto": pres, "cat": caso["cat"], "id": caso["id"],
                                  "ok": correcto(caso, resp), "tokens": _tok(ctx) if ctx else 0, "ms": round(ms, 2),
                                  "falso_recuerdo": falso})
    resumen = {}
    for cfg in CONFIGS:
        for pres in PRESUPUESTOS:
            sel = [f for f in filas if f["config"] == cfg and f["presupuesto"] == pres]
            trampa = [f for f in sel if f["cat"] == "sin_recuerdo"]
            resumen[f"{cfg}@{pres}"] = {
                "exactitud": round(sum(f["ok"] for f in sel) / len(sel), 3),
                "por_categoria": {c: round(sum(f["ok"] for f in sel if f["cat"] == c) / max(1, sum(1 for f in sel if f["cat"] == c)), 3)
                                  for c in CATS},
                "tokens_medios": round(statistics.mean(f["tokens"] for f in sel), 1),
                "ms_p50": round(statistics.median(f["ms"] for f in sel), 2), "ms_p95": round(p95([f["ms"] for f in sel]), 2),
                "trampa_inyectada": round(sum(f["falso_recuerdo"] for f in trampa) / max(1, len(trampa)), 3)}
    return {"modo": "ollama:" + ollama if ollama else "sim", "casos": len(casos), "resumen": resumen, "filas": filas}


def _markdown(r: dict) -> str:
    L = [f"# Evaluación de memoria (P40) · modo {r['modo']} · {r['casos']} casos", "",
         "| config@presupuesto | exactitud | " + " | ".join(CATS) + " | tokens | p50 ms | p95 ms | trampa inyectada* |",
         "|---" * (6 + len(CATS)) + "|"]
    for k, v in r["resumen"].items():
        L.append(f"| {k} | {v['exactitud']:.3f} | " + " | ".join(f"{v['por_categoria'][c]:.2f}" for c in CATS) +
                 f" | {v['tokens_medios']} | {v['ms_p50']} | {v['ms_p95']} | {v['trampa_inyectada']:.2f} |")
    L += ["", "*Modo sim: proporción de casos «sin recuerdo» en los que el recuerdo trampa llegó al contexto (cota superior de "
          "falsos recuerdos). Con --ollama, la columna es la tasa real: el modelo respondió con el valor trampa."]
    return "\n".join(L) + "\n"


def _svg(r: dict) -> str:
    """Curva exactitud-vs-presupuesto (una línea por configuración), SVG sin dependencias."""
    W, H, m = 520, 300, 40
    colores = {"sin_memoria": "#888", "perfil": "#d9822b", "hibrido": "#2b7bd9", "bloques": "#2bb36b"}
    xs = {p: m + i * (W - 2 * m) / (len(PRESUPUESTOS) - 1) for i, p in enumerate(PRESUPUESTOS)}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" font-size="11">',
           f'<line x1="{m}" y1="{H - m}" x2="{W - m}" y2="{H - m}" stroke="#444"/><line x1="{m}" y1="{m}" x2="{m}" y2="{H - m}" stroke="#444"/>']
    for p, x in xs.items():
        out.append(f'<text x="{x}" y="{H - m + 15}" text-anchor="middle">{p}</text>')
    for i, cfg in enumerate(CONFIGS):
        pts = " ".join(f"{xs[p]:.0f},{H - m - r['resumen'][f'{cfg}@{p}']['exactitud'] * (H - 2 * m):.0f}" for p in PRESUPUESTOS)
        out.append(f'<polyline fill="none" stroke="{colores[cfg]}" stroke-width="2" points="{pts}"/>')
        out.append(f'<text x="{W - m - 90}" y="{m + 14 * i}" fill="{colores[cfg]}">{cfg}</text>')
    out.append(f'<text x="{m}" y="{m - 10}">exactitud vs. presupuesto (tokens)</text></svg>')
    return "\n".join(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="memory_eval")
    p.add_argument("--ollama", metavar="MODELO")
    p.add_argument("--url", default="http://127.0.0.1:11434")
    p.add_argument("--baseline")
    p.add_argument("--out", default=str(RAIZ / "eval" / "results"))
    p.add_argument("--regen", action="store_true", help="regenera eval/memory_set.jsonl")
    p.add_argument("--limit", type=int)
    a = p.parse_args(argv)
    if a.regen or not SET.exists():
        write_set()
    casos = load_set()[: a.limit] if a.limit else load_set()
    r = asyncio.run(run(casos, a.ollama, a.url))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "memory-eval.json").write_text(json.dumps({k: v for k, v in r.items() if k != "filas"}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "memory-eval.md").write_text(_markdown(r), encoding="utf-8")
    (out / "memory-eval.svg").write_text(_svg(r), encoding="utf-8")
    with (out / "memory-eval.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(r["filas"][0]))
        w.writeheader()
        w.writerows(r["filas"])
    print(_markdown(r))
    if a.baseline and Path(a.baseline).exists():
        prev = json.loads(Path(a.baseline).read_text(encoding="utf-8"))["resumen"]["bloques@800"]["exactitud"]
        now = r["resumen"]["bloques@800"]["exactitud"]
        if now < prev - 0.03:
            print(f"✗ bloques@800 cae de {prev:.3f} a {now:.3f} (> 3 puntos)", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
