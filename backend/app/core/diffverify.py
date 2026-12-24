"""core/diffverify.py — NEW-97: verificación diferencial base vs candidata y detector de tests debilitados.

1) Replay diferencial. UNA salida grabada del modelo (`Recording`, una sola llamada real o un fixture saneado) se reproduce en
   la rama base (módulo leído de `git show HEAD:ruta`, SOLO lectura) y en la candidata (árbol de trabajo). Las herramientas con
   efectos no se ejecutan: un `SpyTools` registra nombre + huella de argumentos. Se compara byte a byte el resultado parseado
   (contrato del stream NDJSON de Ollama: contenido, tool calls, uso/facturación, cancelación). El informe solo lleva
   FINGERPRINTS sin texto (etapa, pieza, offset, longitud) — también sensibles: retención acotada (`prune_reports`).
2) Tests debilitados. Compara cada test cambiado con su versión en HEAD (AST): tests eliminados, menos asserts, skips/xfail
   nuevos, mocks nuevos, umbrales relajados, `approx` más laxo. Una excepción aprobada se declara en
   docs/dev/test-weakening-exceptions.json con su ADR. No imita bugs de la base: solo informa; decide una persona.
Bucles: este módulo es el bucle INTERNO sintético; la puerta humana es revisar el informe; el bucle externo en uso real (opt-in,
sin efectos en sombra) y el aprendizaje a reglas NO están implementados aquí. Nunca hace commit, push ni deploy.
"""
from __future__ import annotations

import ast
import asyncio
import hashlib
import importlib.util
import json
import os
import subprocess  # nosec B404 — solo `git show`/`git diff`/`git rev-parse` (lectura), lista de argumentos, sin shell
import sys
from dataclasses import dataclass, field
from pathlib import Path

import httpx

# ── git en solo lectura ─────────────────────────────────────────────────────────────────────────────────────────────
_GIT_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT")


def _git(repo: Path, *args: str) -> str:
    if args and args[0] not in ("show", "diff", "rev-parse", "ls-files"):
        raise ValueError("diffverify solo usa git en lectura")
    env = {k: os.environ[k] for k in _GIT_ENV_KEYS if k in os.environ}
    env["GIT_OPTIONAL_LOCKS"] = "0"                                   # ni siquiera refresca el índice
    r = subprocess.run(["git", *args], cwd=str(repo), env=env, capture_output=True, text=True, timeout=60, check=False)  # nosec B603 B607
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} falló ({r.returncode})")
    return r.stdout


def head_source(repo: Path, relpath: str) -> str | None:
    try:
        return _git(repo, "show", f"HEAD:{relpath}")
    except RuntimeError:
        return None


def head_sha(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def load_module_from_source(source: str, name: str):
    spec = importlib.util.spec_from_loader(name, loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod                                           # dataclasses con anotaciones diferidas lo necesitan
    exec(compile(source, f"<{name}>", "exec"), mod.__dict__)          # nosec B102 — código del propio repositorio (HEAD)
    return mod


# ── grabación, espías y replay ──────────────────────────────────────────────────────────────────────────────────────
@dataclass
class Recording:
    """Trozos de bytes tal cual llegaron del modelo. `model_calls` cuenta llamadas REALES (debe ser ≤ 1 por comparación)."""
    chunks: list[bytes]
    model_calls: int = 0

    @classmethod
    async def record(cls, model_call) -> Recording:
        chunks = [bytes(c) async for c in model_call()]
        return cls(chunks, 1)

    def to_json(self) -> dict:
        import base64
        return {"chunks_b64": [base64.b64encode(c).decode() for c in self.chunks]}

    @classmethod
    def from_json(cls, d: dict) -> Recording:
        import base64
        if "chunks_b64" in d:
            return cls([base64.b64decode(c) for c in d["chunks_b64"]])
        return cls([str(c).encode("utf-8") for c in d.get("chunks", [])])


@dataclass
class SpyTools:
    """Sustituye a las herramientas con efectos: registra (nombre, sha256 de los argumentos) y NO ejecuta nada."""
    calls: list[tuple[str, str]] = field(default_factory=list)

    def call(self, name: str, arguments) -> dict:
        dig = hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
        self.calls.append((str(name), dig))
        return {"ok": True, "spy": True}


def _response(chunks: list[bytes]) -> httpx.Response:
    async def gen():
        for c in chunks:
            yield c
    return httpx.Response(200, content=gen(), headers={"content-type": "application/x-ndjson"})


async def replay_ndjson(mod, rec: Recording, *, spies: SpyTools, cancel_after: int | None = None) -> dict:
    """Reproduce la grabación con `mod.ndjson` (contrato de inference/ollama_http). Devuelve eventos normalizados."""
    events: list[dict] = []
    billing: list[dict] = []
    stats = mod.NDJSONStats()
    error = None
    agen = mod.ndjson(_response(rec.chunks), stats)
    try:
        async for d in agen:
            msg = d.get("message") or {}
            if msg.get("content"):
                events.append({"stage": "content", "text": msg["content"]})
            if msg.get("thinking"):
                events.append({"stage": "thinking", "text": msg["thinking"]})
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                spies.call(fn.get("name"), fn.get("arguments"))
                events.append({"stage": "tool_call", "text": json.dumps(fn, sort_keys=True, ensure_ascii=False)})
            if d.get("done"):
                billing.append({"prompt_eval_count": d.get("prompt_eval_count"), "eval_count": d.get("eval_count")})
            if cancel_after is not None and len(events) >= cancel_after:
                events.append({"stage": "cancelled", "text": ""})
                break
    except Exception as exc:                                             # noqa: BLE001 — el tipo de error es parte del contrato
        error = type(exc).__name__
    finally:
        await agen.aclose()
    return {"events": events, "billing": billing, "error": error, "invalid": stats.invalid, "tools": list(spies.calls)}


def fingerprints(events: list[dict]) -> list[dict]:
    """Etapa, pieza, offset y longitud (en bytes UTF-8): NUNCA el texto."""
    out, off = [], 0
    for i, e in enumerate(events):
        n = len(e.get("text", "").encode("utf-8", "surrogatepass"))
        out.append({"stage": e["stage"], "piece": i, "offset": off, "len": n})
        off += n
    return out


def compare(base: dict, cand: dict) -> list[dict]:
    """Diferencias SIN texto: dónde (etapa/pieza) y qué tipo; el contenido se compara en memoria y no sale de aquí."""
    diffs = []
    be, ce = base["events"], cand["events"]
    if len(be) != len(ce):
        diffs.append({"kind": "event_count", "base": len(be), "cand": len(ce)})
    for i, (a, b) in enumerate(zip(be, ce, strict=False)):
        if a["stage"] != b["stage"]:
            diffs.append({"kind": "stage", "piece": i, "base": a["stage"], "cand": b["stage"]})
        elif a.get("text", "").encode("utf-8", "surrogatepass") != b.get("text", "").encode("utf-8", "surrogatepass"):
            diffs.append({"kind": "bytes", "piece": i, "stage": a["stage"], "base_len": len(a.get("text", "")),
                          "cand_len": len(b.get("text", ""))})
    for k in ("billing", "error", "invalid"):
        if base[k] != cand[k]:
            diffs.append({"kind": k})
    if base["tools"] != cand["tools"]:
        diffs.append({"kind": "tools", "base": len(base["tools"]), "cand": len(cand["tools"])})
    return diffs


async def differential(base_mod, cand_mod, rec: Recording, *, cancel_after: int | None = None, config: str = "default",
                       sha: str | None = None) -> dict:
    """Ambas ramas con la MISMA grabación (cero llamadas extra al modelo) y espías separados. Informe sin texto."""
    calls_before = rec.model_calls
    sb, sc = SpyTools(), SpyTools()
    rb = await replay_ndjson(base_mod, rec, spies=sb, cancel_after=cancel_after)
    rc = await replay_ndjson(cand_mod, rec, spies=sc, cancel_after=cancel_after)
    if rec.model_calls != calls_before:
        raise RuntimeError("el replay no debe llamar al modelo")
    fp = fingerprints(rc["events"])
    stages: dict[str, int] = {}
    for f in fp:
        stages[f["stage"]] = stages.get(f["stage"], 0) + 1
    return {"sha": sha, "config": config, "model_calls": rec.model_calls, "diffs": compare(rb, rc),
            "fingerprints": fp, "n_fingerprints": len(fp), "stages": stages,
            "billing_base": rb["billing"], "billing_cand": rc["billing"], "tool_calls": len(rc["tools"])}


def prune_reports(folder: Path, keep: int = 20) -> list[Path]:
    """Retención acotada de informes (también los fingerprints son sensibles). Devuelve los retirados."""
    files = sorted(folder.glob("diffverify-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    gone = files[keep:]
    for p in gone:
        p.unlink()
    return gone


# ── detector de tests debilitados ───────────────────────────────────────────────────────────────────────────────────
_MOCK_NAMES = {"setattr", "setitem", "setenv", "patch", "MagicMock", "Mock", "AsyncMock", "object", "dict"}
_ORDER = {ast.Lt: "lt", ast.LtE: "lt", ast.Gt: "gt", ast.GtE: "gt"}


def _dotted(node) -> str:
    if isinstance(node, ast.Attribute):
        return _dotted(node.value) + "." + node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _num(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        v = _num(node.operand)
        return None if v is None else -v
    return None


def _profile(fn: ast.AST) -> dict:
    p = {"asserts": 0, "raises": 0, "skips": 0, "mocks": 0, "thresholds": {}, "approx": {}}
    for dec in getattr(fn, "decorator_list", []):
        d = _dotted(dec)
        if d.endswith(("mark.skip", "mark.skipif", "mark.xfail")):
            p["skips"] += 1
    for n in ast.walk(fn):
        if isinstance(n, ast.Assert):
            p["asserts"] += 1
            for cmp in [x for x in ast.walk(n.test) if isinstance(x, ast.Compare)]:
                left = cmp.left
                for op, right in zip(cmp.ops, cmp.comparators, strict=False):
                    kind = _ORDER.get(type(op))
                    if kind:
                        v = _num(right)
                        if v is not None:
                            p["thresholds"][(ast.dump(left), kind)] = v
                        v2 = _num(left)
                        if v2 is not None:                     # 0.5 < x ⇒ x > 0.5
                            p["thresholds"][(ast.dump(right), "gt" if kind == "lt" else "lt")] = v2
                    left = right
        elif isinstance(n, ast.Call):
            d = _dotted(n.func)
            last = d.rsplit(".", 1)[-1]
            if d.endswith(("pytest.raises", "pytest.warns")):
                p["raises"] += 1
            elif d.endswith(("pytest.skip", "pytest.xfail", "pytest.importorskip")):
                p["skips"] += 1
            elif last in _MOCK_NAMES and ("monkeypatch" in d or "mock" in d.lower() or last in ("MagicMock", "Mock", "AsyncMock")):
                p["mocks"] += 1
            elif d.endswith("approx"):
                for kw in n.keywords:
                    v = _num(kw.value)
                    if kw.arg in ("rel", "abs") and v is not None:
                        p["approx"][(ast.dump(n.args[0]) if n.args else "", kw.arg)] = v
    return p


def _tests(src: str) -> dict[str, dict]:
    tree = ast.parse(src)
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test"):
            out[node.name] = _profile(node)
    return out


def analyze_test_change(old_src: str, new_src: str, path: str = "") -> list[dict]:
    old, new = _tests(old_src), _tests(new_src)
    f = []

    def add(test, kind, **kw):
        f.append({"path": path, "test": test, "kind": kind, **kw})
    for name, o in old.items():
        n = new.get(name)
        if n is None:
            add(name, "removed_test")
            continue
        if n["asserts"] + n["raises"] < o["asserts"] + o["raises"]:
            add(name, "fewer_asserts", base=o["asserts"] + o["raises"], cand=n["asserts"] + n["raises"])
        if n["skips"] > o["skips"]:
            add(name, "new_skip")
        if n["mocks"] > o["mocks"]:
            add(name, "new_mock", base=o["mocks"], cand=n["mocks"])
        for key, v in o["thresholds"].items():
            nv = n["thresholds"].get(key)
            if nv is not None and ((key[1] == "lt" and nv > v) or (key[1] == "gt" and nv < v)):
                add(name, "relaxed_threshold", base=v, cand=nv)
        for key, v in o["approx"].items():
            nv = n["approx"].get(key)
            if nv is not None and nv > v:
                add(name, "approx_loosened", base=v, cand=nv)
    return f


def load_exceptions(path: Path) -> list[dict]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in d.get("exceptions", []) if isinstance(e, dict) and e.get("adr")]   # sin ADR no hay excepción


def check_against_head(repo: Path, paths: list[str] | None = None, exceptions: list[dict] | None = None) -> list[dict]:
    """Hallazgos en tests cambiados respecto a HEAD (archivos nuevos no tienen base: no se evalúan; borrados: removed_file)."""
    if paths is None:
        paths = [p for p in _git(repo, "diff", "--name-only", "HEAD", "--", "tests").splitlines() if p.endswith(".py")]
    exc = exceptions or []
    out = []
    for rel in paths:
        old = head_source(repo, rel)
        if old is None:
            continue
        fp = repo / rel
        if not fp.exists():
            out.append({"path": rel, "test": "*", "kind": "removed_file"})
            continue
        try:
            out += analyze_test_change(old, fp.read_text(encoding="utf-8"), rel)
        except SyntaxError:
            out.append({"path": rel, "test": "*", "kind": "unparseable"})
    for x in out:
        x["approved"] = next((e["adr"] for e in exc if e.get("path") == x["path"] and e.get("test") in (x["test"], "*")
                              and e.get("kind") in (x["kind"], "*")), None)
    return out


def run_differential_sync(*a, **k) -> dict:
    return asyncio.run(differential(*a, **k))
