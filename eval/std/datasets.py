"""eval/std/datasets.py — catálogo, descarga CON CONSENTIMIENTO y carga OFFLINE de los datasets de los benchmarks públicos.

Nada se descarga solo. En el Mac:

    scripts/mac/descargar-benchmarks.command                 # lista, tamaños, licencias y fuentes; pide «acepto»
    python -m eval.std.datasets --listar
    python -m eval.std.datasets --descargar ifeval,gsm8k,mmlu_pro,bfcl
    python -m eval.std.datasets --verificar                  # recalcula sha256 de todo lo descargado

Carpeta de datos: `$ANDROMEDA_BENCH_DATA` o `~/AndromedaBenchData` (FUERA del repositorio; se niega a usar una carpeta dentro).
Fuentes: solo las oficiales (Hugging Face de los autores, GitHub/releases de los autores). Versión fijada:
· Hugging Face / GitHub: la `revision` del catálogo; si es una rama («main»), en la primera descarga se resuelve al COMMIT y
  queda fijado en `lock.json`; las siguientes descargas usan ese commit y comprueban el sha256 de cada fichero.
· Releases (EvalPlus): etiqueta fija en la URL + sha256 en `lock.json`.
Datasets con términos («gated», p. ej. GPQA): hay que aceptarlos en la página del dataset con TU cuenta y exportar `HF_TOKEN`;
el script lo explica y NO lo salta. GPQA pide además no publicar sus ejemplos: los resultados nunca guardan textos de ítems.
Parquet: se convierte a JSONL al descargar (con pyarrow o duckdb si están en el .venv); después todo funciona sin ellos y sin red.
"""
from __future__ import annotations

import base64
import fnmatch
import gzip
import hashlib
import io
import json
import os
import pickle
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
MENSAJE_NO_DISPONIBLE = "no disponible: ejecuta descargar-benchmarks (scripts/mac/descargar-benchmarks.command)"

# licencia_verificada=False: la licencia escrita es la que figura en la ficha del dataset según nuestro conocimiento; el script
# pide comprobarla en la página oficial antes de aceptar. tamano_mb: orientativo; el script muestra el tamaño real de la fuente.
CATALOGO: dict[str, dict] = {
    "mmlu_pro": {"nombre": "MMLU-Pro", "fuente": "hf", "repo": "TIGER-Lab/MMLU-Pro", "revision": "main",
                 "ficheros": ["data/test-*.parquet", "data/validation-*.parquet"], "licencia": "MIT", "tamano_mb": 9,
                 "gated": False, "pagina": "https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro"},
    "gpqa": {"nombre": "GPQA (Diamond)", "fuente": "hf", "repo": "Idavidrein/gpqa", "revision": "main",
             "ficheros": ["gpqa_diamond.csv"], "licencia": "CC-BY-4.0", "tamano_mb": 1, "gated": True,
             "terminos": "Acepta las condiciones en la página del dataset (con tu cuenta de Hugging Face). Los autores piden NO "
                         "publicar ejemplos en texto plano: aquí solo se usan en local y los resultados no guardan textos.",
             "pagina": "https://huggingface.co/datasets/Idavidrein/gpqa"},
    "arc_challenge": {"nombre": "ARC-Challenge", "fuente": "hf", "repo": "allenai/ai2_arc", "revision": "main",
                      "ficheros": ["ARC-Challenge/test-*.parquet"], "licencia": "CC-BY-SA-4.0", "tamano_mb": 1, "gated": False,
                      "pagina": "https://huggingface.co/datasets/allenai/ai2_arc"},
    "gsm8k": {"nombre": "GSM8K", "fuente": "github", "repo": "openai/grade-school-math", "revision": "master",
              "ficheros": ["grade_school_math/data/test.jsonl"], "licencia": "MIT", "tamano_mb": 1, "gated": False,
              "pagina": "https://github.com/openai/grade-school-math"},
    "math500": {"nombre": "MATH-500", "fuente": "hf", "repo": "HuggingFaceH4/MATH-500", "revision": "main",
                "ficheros": ["test.jsonl"], "licencia": "MIT", "tamano_mb": 1, "gated": False,
                "pagina": "https://huggingface.co/datasets/HuggingFaceH4/MATH-500"},
    "aime": {"nombre": "AIME 2022–2024 (validación AIMO)", "fuente": "hf", "repo": "AI-MO/aimo-validation-aime", "revision": "main",
             "ficheros": ["*.parquet", "*/*.parquet"], "licencia": "ver ficha (problemas © MAA)", "tamano_mb": 1, "gated": False,
             "pagina": "https://huggingface.co/datasets/AI-MO/aimo-validation-aime"},
    "ifeval": {"nombre": "IFEval", "fuente": "hf", "repo": "google/IFEval", "revision": "main",
               "ficheros": ["ifeval_input_data.jsonl"], "licencia": "Apache-2.0", "tamano_mb": 1, "gated": False,
               "pagina": "https://huggingface.co/datasets/google/IFEval"},
    "humanevalplus": {"nombre": "HumanEval+", "fuente": "url", "revision": "v0.1.10",
                      "url": "https://github.com/evalplus/humanevalplus_release/releases/download/v0.1.10/HumanEvalPlus.jsonl.gz",
                      "ficheros": ["HumanEvalPlus.jsonl.gz"], "licencia": "Apache-2.0", "tamano_mb": 10, "gated": False,
                      "pagina": "https://github.com/evalplus/evalplus"},
    "mbppplus": {"nombre": "MBPP+", "fuente": "url", "revision": "v0.2.0",
                 "url": "https://github.com/evalplus/mbppplus_release/releases/download/v0.2.0/MbppPlus.jsonl.gz",
                 "ficheros": ["MbppPlus.jsonl.gz"], "licencia": "Apache-2.0 (MBPP original: CC-BY-4.0)", "tamano_mb": 20,
                 "gated": False, "pagina": "https://github.com/evalplus/evalplus"},
    "bfcl": {"nombre": "BFCL v3 (no ejecutable)", "fuente": "hf", "repo": "gorilla-llm/Berkeley-Function-Calling-Leaderboard",
             "revision": "main", "ficheros": [f"{p}BFCL_v3_{c}.json" for p in ("", "possible_answer/")
                                              for c in ("simple", "multiple", "parallel", "parallel_multiple", "irrelevance")],
             "licencia": "Apache-2.0", "tamano_mb": 3, "gated": False,
             "pagina": "https://huggingface.co/datasets/gorilla-llm/Berkeley-Function-Calling-Leaderboard"},
    "livecodebench": {"nombre": "LiveCodeBench (code_generation_lite, últimas versiones)", "fuente": "hf",
                      "repo": "livecodebench/code_generation_lite", "revision": "main", "ficheros": ["test5.jsonl", "test6.jsonl"],
                      "licencia": "ver ficha (problemas de AtCoder/LeetCode/Codeforces)", "tamano_mb": 1500, "gated": False,
                      "pagina": "https://huggingface.co/datasets/livecodebench/code_generation_lite"},
    "mmmu": {"nombre": "MMMU (validación)", "fuente": "hf", "repo": "MMMU/MMMU", "revision": "main",
             "ficheros": ["*/validation-*.parquet"], "licencia": "Apache-2.0", "tamano_mb": 650, "gated": False,
             "pagina": "https://huggingface.co/datasets/MMMU/MMMU"},
    "tau2": {"nombre": "τ²-bench (repositorio, para el runner oficial)", "fuente": "github_zip", "repo": "sierra-research/tau2-bench",
             "revision": "main", "ficheros": ["repo.zip"], "licencia": "MIT", "tamano_mb": 30, "gated": False,
             "pagina": "https://github.com/sierra-research/tau2-bench"},
}
for _k, _v in CATALOGO.items():
    _v.setdefault("licencia_verificada", False)


class NoDisponible(Exception):
    def __init__(self, dataset: str, motivo: str = MENSAJE_NO_DISPONIBLE):
        self.dataset, self.motivo = dataset, motivo
        super().__init__(f"{dataset}: {motivo}")


def carpeta_datos() -> Path:
    p = Path(os.environ.get("ANDROMEDA_BENCH_DATA") or Path.home() / "AndromedaBenchData").expanduser().resolve()
    if p == RAIZ or RAIZ in p.parents:
        raise ValueError(f"la carpeta de datos no puede estar dentro del repositorio ({p}); usa ANDROMEDA_BENCH_DATA fuera")
    return p


def _lock_path(base: Path | None = None) -> Path:
    return (base or carpeta_datos()) / "lock.json"


def leer_lock(base: Path | None = None) -> dict:
    try:
        return json.loads(_lock_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _escribir_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def sha256_de(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def estado(ds: str, base: Path | None = None) -> dict:
    """{"disponible": bool, "motivo", "commit", "huella"} — sin leer los datos enteros."""
    if ds not in CATALOGO:
        return {"disponible": False, "motivo": f"dataset desconocido: {ds}"}
    try:
        base = base or carpeta_datos()
    except ValueError as e:
        return {"disponible": False, "motivo": str(e)}
    ent = leer_lock(base).get(ds)
    if not ent:
        return {"disponible": False, "motivo": MENSAJE_NO_DISPONIBLE}
    falta = [r for r in ent.get("ficheros", {}) if not (base / ds / r).exists()]
    if falta:
        return {"disponible": False, "motivo": f"faltan ficheros ({', '.join(falta[:3])}): {MENSAJE_NO_DISPONIBLE}"}
    huella = hashlib.sha256(json.dumps({k: v.get("sha256") for k, v in sorted(ent["ficheros"].items())}).encode()).hexdigest()[:16]
    return {"disponible": True, "motivo": "", "commit": ent.get("commit"), "revision": ent.get("revision"), "huella": huella,
            "fecha": ent.get("fecha")}


# ── carga offline ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _jsonl(p: Path) -> list[dict]:
    abrir = gzip.open if p.suffix == ".gz" else open
    with abrir(p, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def _filas(base: Path, ds: str, patron: str) -> list[dict]:
    ent = leer_lock(base).get(ds) or {}
    out = []
    for r in sorted(ent.get("ficheros", {})):
        if not fnmatch.fnmatch(r, patron):
            continue
        p = base / ds / r
        conv = ent.get("convertidos", {}).get(r)
        if conv:
            out += _jsonl(base / ds / conv)
        elif r.endswith(".csv"):
            import csv
            with open(p, encoding="utf-8", newline="") as f:
                out += list(csv.DictReader(f))
        elif r.endswith(".parquet"):
            raise NoDisponible(ds, "parquet sin convertir: vuelve a ejecutar descargar-benchmarks con pyarrow o duckdb en el .venv")
        else:
            out += _jsonl(p)
    return out


class _SoloDatos(pickle.Unpickler):
    def find_class(self, module, name):                # nunca construye objetos: solo tipos básicos
        raise pickle.UnpicklingError(f"objeto no permitido en pruebas privadas: {module}.{name}")


def lcb_privadas(s: str) -> list[dict]:
    """Pruebas privadas de LiveCodeBench: base64 → zlib → pickle(str JSON). Se decodifica SIN ejecutar objetos."""
    try:
        return json.loads(s)
    except ValueError:
        pass
    crudo = zlib.decompress(base64.b64decode(s.encode()))
    v = _SoloDatos(io.BytesIO(crudo)).load()
    return json.loads(v) if isinstance(v, (str, bytes)) else v


def cargar(ds: str, base: Path | None = None) -> tuple[list[dict], dict]:
    """→ (ítems normalizados con «id», meta {dataset, commit, revision, huella, n_total}). Lanza NoDisponible."""
    base = base or carpeta_datos()
    st = estado(ds, base)
    if not st["disponible"]:
        raise NoDisponible(ds, st["motivo"])
    items: list[dict]
    if ds == "mmlu_pro":
        test = _filas(base, ds, "data/test-*")
        val = _filas(base, ds, "data/validation-*")
        items = [{**x, "id": str(x["question_id"]), "_split": "test"} for x in test]
        items += [{**x, "id": "val-" + str(x["question_id"]), "_split": "validation"} for x in val]
    elif ds == "gpqa":
        items = [{**x, "id": x.get("Record ID") or str(i)} for i, x in enumerate(_filas(base, ds, "*.csv"))]
    elif ds == "arc_challenge":
        items = [dict(x) for x in _filas(base, ds, "*")]
    elif ds == "gsm8k":
        items = [{**x, "id": f"test-{i}"} for i, x in enumerate(_filas(base, ds, "*"))]
    elif ds == "math500":
        items = [{**x, "id": x.get("unique_id") or str(i)} for i, x in enumerate(_filas(base, ds, "*"))]
    elif ds == "aime":
        items = []
        for i, x in enumerate(_filas(base, ds, "*")):
            low = {k.lower(): v for k, v in x.items()}
            items.append({"id": str(low.get("id", i)), "problem": low.get("problem") or low.get("question"), "answer": low.get("answer"),
                          "url": low.get("url")})
    elif ds == "ifeval":
        items = [{**x, "id": str(x.get("key"))} for x in _filas(base, ds, "*")]
    elif ds in ("humanevalplus", "mbppplus"):
        items = [{**x, "id": str(x["task_id"])} for x in _filas(base, ds, "*")]
    elif ds == "bfcl":
        verdad = {x["id"]: x for x in _filas(base, ds, "possible_answer/*")}
        items = [{**x, "ground_truth": (verdad.get(x["id"]) or {}).get("ground_truth", [])}
                 for x in _filas(base, ds, "BFCL_v3_*")]
    elif ds == "livecodebench":
        items = [{**x, "id": str(x["question_id"])} for x in _filas(base, ds, "*")]
    elif ds == "mmmu":
        items = [dict(x) for x in _filas(base, ds, "*")]
    else:
        raise NoDisponible(ds, "este dataset lo usa un runner externo, no se carga aquí")
    meta = {"dataset": ds, "commit": st.get("commit"), "revision": st.get("revision"), "huella": st.get("huella"),
            "n_total": len(items)}
    return items, meta


# ── descarga (solo en el Mac, con consentimiento) ───────────────────────────────────────────────────────────────────────
def _req(url: str, token: str | None = None):
    h = {"User-Agent": "andromeda-bench/1"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=h)


def _token_hf() -> str | None:
    t = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if t:
        return t.strip()
    p = Path.home() / ".cache" / "huggingface" / "token"
    try:
        return p.read_text().strip() or None
    except OSError:
        return None


def _json_url(url: str, abrir, token=None) -> dict:
    with abrir(_req(url, token), timeout=60) as r:
        return json.loads(r.read().decode())


def _explica_http(ds: str, e: urllib.error.HTTPError) -> str:
    c = CATALOGO[ds]
    if e.code in (401, 403) and c.get("gated"):
        return (f"{c['nombre']} tiene términos de acceso: entra en {c['pagina']}, acéptalos con tu cuenta y exporta HF_TOKEN "
                f"(token de lectura). No se intenta saltar. ({e.code})")
    if e.code in (401, 403):
        return f"acceso denegado ({e.code}) en {c['pagina']}"
    return f"HTTP {e.code} al descargar de {c['pagina']}"


def resolver(ds: str, abrir=urllib.request.urlopen, lock: dict | None = None) -> dict:
    """Commit fijado y lista de ficheros con su URL. Si el lock ya tiene commit, se usa ese (versión fijada)."""
    c = CATALOGO[ds]
    previo = (lock or {}).get(ds) or {}
    if c["fuente"] == "url":
        return {"commit": c["revision"], "ficheros": {c["ficheros"][0]: {"url": c["url"], "bytes": None}}}
    if c["fuente"] in ("github", "github_zip"):
        commit = previo.get("commit") or _json_url(f"https://api.github.com/repos/{c['repo']}/commits/{c['revision']}", abrir)["sha"]
        if c["fuente"] == "github_zip":
            return {"commit": commit, "ficheros": {"repo.zip": {"url": f"https://github.com/{c['repo']}/archive/{commit}.zip", "bytes": None}}}
        return {"commit": commit, "ficheros": {f: {"url": f"https://raw.githubusercontent.com/{c['repo']}/{commit}/{f}", "bytes": None}
                                               for f in c["ficheros"]}}
    tok = _token_hf()
    rev = previo.get("commit") or c["revision"]
    info = _json_url(f"https://huggingface.co/api/datasets/{c['repo']}/revision/{rev}?blobs=true", abrir, tok)
    commit = info.get("sha") or rev
    sib = {s["rfilename"]: s.get("size") for s in info.get("siblings", [])}
    elegidos = {f: sib[f] for f in sib if any(fnmatch.fnmatch(f, p) for p in c["ficheros"])}
    return {"commit": commit, "ficheros": {f: {"url": f"https://huggingface.co/datasets/{c['repo']}/resolve/{commit}/{f}", "bytes": b}
                                           for f, b in sorted(elegidos.items())}}


def _bajar(url: str, destino: Path, abrir, token=None) -> tuple[str, int]:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(destino.name + ".part")
    h, n = hashlib.sha256(), 0
    with abrir(_req(url, token), timeout=120) as r, open(tmp, "wb") as f:
        for b in iter(lambda: r.read(1 << 20), b""):
            h.update(b)
            n += len(b)
            f.write(b)
    os.replace(tmp, destino)
    return h.hexdigest(), n


def _parquet_a_jsonl(p: Path, destino: Path) -> None:
    try:
        import pyarrow.parquet as pq                   # noqa: PLC0415 — opcional
        filas = pq.read_table(p).to_pylist()
    except ImportError:
        try:
            import duckdb                              # noqa: PLC0415 — opcional (extras)
            con = duckdb.connect()
            cur = con.execute("SELECT * FROM read_parquet(?)", [str(p)])
            cols = [d[0] for d in cur.description]
            filas = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
        except ImportError:
            raise NoDisponible(p.name, "para convertir parquet hace falta pyarrow o duckdb en el .venv (pip install pyarrow)") from None

    def _js(v):
        if isinstance(v, (bytes, bytearray)):
            return {"__b64__": base64.b64encode(v).decode()}
        if isinstance(v, dict):
            return {k: _js(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [_js(x) for x in v]
        if hasattr(v, "tolist"):
            return _js(v.tolist())
        return v
    with open(destino, "w", encoding="utf-8") as f:
        for r in filas:
            f.write(json.dumps(_js(r), ensure_ascii=False, default=str) + "\n")


def descargar(ids: list[str], *, base: Path | None = None, abrir=urllib.request.urlopen, log=print) -> dict:
    """Descarga los `ids` (ya consentidos por quien llama), fija commit + sha256 en lock.json y convierte parquet. → {id: ok|motivo}."""
    base = base or carpeta_datos()
    lock = leer_lock(base)
    out = {}
    for ds in ids:
        c = CATALOGO[ds]
        try:
            r = resolver(ds, abrir, lock)
            if not r["ficheros"]:
                out[ds] = "la fuente no tiene los ficheros esperados (¿cambió la estructura del repositorio?)"
                continue
            previo = (lock.get(ds) or {}).get("ficheros", {})
            ent = {"fuente": c["fuente"], "repo": c.get("repo") or c.get("url"), "revision": c["revision"], "commit": r["commit"],
                   "licencia": c["licencia"], "fecha": time.strftime("%Y-%m-%d"), "ficheros": {}, "convertidos": {}}
            tok = _token_hf() if c["fuente"] == "hf" else None
            for rel, f in r["ficheros"].items():
                dst = base / ds / rel
                sha, n = _bajar(f["url"], dst, abrir, tok)
                if rel in previo and previo[rel].get("sha256") not in (None, sha):
                    dst.unlink(missing_ok=True)
                    raise ValueError(f"sha256 de {rel} no coincide con el fijado en lock.json: NO se usa (borra la entrada para re-fijar)")
                ent["ficheros"][rel] = {"sha256": sha, "bytes": n, "url": f["url"]}
                if rel.endswith(".parquet"):
                    conv = rel[:-len(".parquet")] + ".jsonl"
                    _parquet_a_jsonl(dst, base / ds / conv)
                    ent["convertidos"][rel] = conv
            lock[ds] = ent
            _escribir_json(_lock_path(base), lock)
            out[ds] = "ok"
            log(f"  {ds}: ok (commit {str(r['commit'])[:12]}, {len(ent['ficheros'])} ficheros)")
        except urllib.error.HTTPError as e:
            out[ds] = _explica_http(ds, e)
            log(f"  {ds}: {out[ds]}")
        except (urllib.error.URLError, OSError, ValueError, KeyError, NoDisponible) as e:
            out[ds] = f"{type(e).__name__}: {e}"
            log(f"  {ds}: {out[ds]}")
    return out


def verificar(base: Path | None = None) -> dict:
    base = base or carpeta_datos()
    res = {}
    for ds, ent in leer_lock(base).items():
        malos = [r for r, f in ent.get("ficheros", {}).items()
                 if not (base / ds / r).exists() or sha256_de(base / ds / r) != f.get("sha256")]
        res[ds] = "ok" if not malos else f"sha256 distinto o falta: {', '.join(malos[:3])}"
    return res


def tabla(ids: list[str] | None = None) -> str:
    L = ["id             tamaño   licencia                         acceso   fuente"]
    for k in ids or CATALOGO:
        c = CATALOGO[k]
        L.append(f"{k:<14} ~{c['tamano_mb']:>4} MB  {c['licencia'][:32]:<32} {'TÉRMINOS' if c['gated'] else 'abierto ':<8} {c['pagina']}")
    L.append("Licencias según la ficha de cada dataset: compruébalas en la página oficial antes de aceptar.")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Datasets de benchmarks públicos (descarga con consentimiento, uso offline)")
    ap.add_argument("--listar", action="store_true")
    ap.add_argument("--descargar", default="", help="ids separados por coma (o «rapido» = los del perfil rápido)")
    ap.add_argument("--acepto-licencias", action="store_true", help="no preguntar (ya leíste la tabla y aceptas las licencias)")
    ap.add_argument("--verificar", action="store_true")
    a = ap.parse_args(argv)
    if a.verificar:
        for k, v in verificar().items():
            print(f"{k}: {v}")
        return 0
    if a.descargar:
        ids = ["ifeval", "bfcl", "gsm8k", "mmlu_pro"] if a.descargar == "rapido" else [x.strip() for x in a.descargar.split(",") if x.strip()]
        malos = [x for x in ids if x not in CATALOGO]
        if malos:
            print(f"desconocidos: {', '.join(malos)}")
            return 2
        print(f"Carpeta de datos: {carpeta_datos()}\n" + tabla(ids))
        for x in ids:
            if CATALOGO[x].get("terminos"):
                print(f"\n{CATALOGO[x]['nombre']}: {CATALOGO[x]['terminos']}")
        if not a.acepto_licencias and input("\nEscribe «acepto» para descargar estos datasets: ").strip().lower() != "acepto":
            print("No se descarga nada.")
            return 1
        r = descargar(ids)
        return 0 if all(v == "ok" for v in r.values()) else 1
    print(f"Carpeta de datos: {carpeta_datos()}\n" + tabla())
    for k in CATALOGO:
        print(f"  {k}: {'disponible' if estado(k)['disponible'] else estado(k)['motivo']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
