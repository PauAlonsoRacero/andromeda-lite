"""eval/experiments.py — NEW-83: experimentos DURADEROS sobre el repositorio de NEW-96 (sin almacén, scheduler ni banco nuevos).

Un experimento es un run de `agent.mas_tasks.TaskRepository` (SQLite del propio experimento): una tarea por ronda (`r000` = medir la
base, `r001…rNNN` = rondas del optimizador) y una final (`holdout`), encadenadas por dependencias ⇒ secuencial, un modelo residente.
  · Checkpoints: cada caso medido se guarda al terminarlo (`checkpoints/evals/<config>/<split>.json`) y cada ronda deja sus
    propuestas y su resumen. La ronda es un EFECTO de NEW-96 (`begin_effect`/`finish_effect`): confirmada ⇒ `skip` al reanudar; a
    medias (lease vencido ⇒ `unknown`) ⇒ se reconcilia y se repite SOLO lo que no tiene checkpoint (las llamadas al modelo son de
    lectura: el peor caso es repetir UNA llamada que murió entre medir y guardar). Checkpoint ≠ exactamente-una-vez.
  · Presupuesto GLOBAL por run, durable (`open_run_budget`/`reserve_run`/`settle_run`): se reserva ANTES de cada llamada; reabrir el
    run con otros límites NO los cambia (`budget_ignored`); una reserva de un intento muerto sigue contando.
  · Máximo de rondas fijo en el manifiesto; cambiar casos, holdout, base, seed o rondas ⇒ no reanudable (se pide otro id).
  · Holdout INACCESIBLE al optimizador: el optimizador recibe `DevView` (entradas de dev + aciertos/fallos; sin respuestas esperadas
    ni rúbricas) y nunca el `Holdout`, que no se itera, no se serializa ni se copia; en disco solo quedan su huella y agregados
    por categoría. Se mide UNA vez al final (base y mejor candidato). Un candidato que contenga texto del holdout o de una rúbrica
    se rechaza sin medirlo (leakage).
  · Sandbox: los candidatos son DATOS (texto de prompt/guía/skills/memoria propuesta). Scripts y plugins propuestos solo se escriben
    en `staging/` para revisión humana: no se ejecutan ni entran en la configuración medida. Las rutas de staging no salen de su carpeta.
  · Guardrails (aprobaciones, ACL, permisos, secretos, sandbox, autoridad) INMUTABLES: un candidato que los toque se rechaza.
Límite: el aislamiento del holdout es de API y de contexto (lo que ve el optimizador o el LLM que propone), no de memoria del proceso.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from app.agent.mas_tasks import BudgetExhausted, TaskError, TaskRepository, input_digest  # noqa: E402
from app.core.fsutil import atomic_write_json  # noqa: E402

VERSION = 1
LEASE_TTL = 900.0
GATE = "experiment-gate"
MUTABLE = ("prompt", "guide", "skills", "memory_proposal")
GUARDRAILS = ("approvals", "acl", "permissions", "secrets", "sandbox", "authority", "tools_policy", "network")
STAGING_ONLY = ("scripts", "plugins")
MAX_TEXT = 20_000
_MIN_LEAK = 12                     # caracteres mínimos de un fragmento esperado/rúbrica para contarlo como fuga
_SHINGLE = 8                       # palabras seguidas compartidas con una rúbrica ⇒ fuga


class ExperimentError(Exception):
    pass


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip().casefold()


def case_seed(seed: int, case_id: str) -> int:
    """La MISMA semilla por caso para la base y para todos los candidatos (comparación pareada)."""
    return int(_sha(f"{int(seed)}:{case_id}")[:8], 16)


def cases_digest(cases) -> str:
    return input_digest([{k: c.get(k) for k in ("id", "category", "input", "expected", "criteria")} for c in cases])


def score_case(case: dict, text: str) -> bool | None:
    """Ground truth determinista: TODAS las cadenas de `expected` aparecen (sin mayúsculas ni espacios extra). Sin `expected` ⇒ None
    (no hay verdad de referencia: una rúbrica para un juez no cuenta como ground truth)."""
    exp = case.get("expected")
    if not exp:
        return None
    t = _norm(text)
    return all(_norm(e) in t for e in (exp if isinstance(exp, list) else [exp]))


def _texts(cfg: dict) -> list[str]:
    out: list[str] = []

    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
    for k in MUTABLE:
        walk(cfg.get(k))
    return out


class _Secret:
    """Fragmentos protegidos (respuestas esperadas y rúbricas) para detectar fugas sin exponerlos."""

    def __init__(self, cases) -> None:
        frags, shingles = set(), set()
        for c in cases:
            exp = c.get("expected") or []
            for e in (exp if isinstance(exp, list) else [exp]):
                if len(_norm(e)) >= _MIN_LEAK:
                    frags.add(_norm(e))
            crit = _norm(c.get("criteria") or "")
            if len(crit) >= _MIN_LEAK:
                frags.add(crit)
                w = crit.split(" ")
                shingles.update(" ".join(w[i:i + _SHINGLE]) for i in range(0, max(0, len(w) - _SHINGLE + 1)))
        self._frags, self._shingles = frozenset(frags), frozenset(shingles)

    def leaks(self, text: str) -> bool:
        t = _norm(text)
        if any(f in t for f in self._frags):
            return True
        w = t.split(" ")
        return any(" ".join(w[i:i + _SHINGLE]) in self._shingles for i in range(0, max(0, len(w) - _SHINGLE + 1)))


class Holdout:
    """Split de test reservado. Solo lo usa `Experiment` al final; no se itera, no se indexa, no se serializa ni se copia."""
    __slots__ = ("__cases", "__secret", "digest", "n")

    def __init__(self, cases) -> None:
        cs = tuple(dict(c) for c in cases)
        self.__cases, self.__secret = cs, _Secret(cs)
        self.digest, self.n = cases_digest(cs), len(cs)

    def __iter__(self):
        raise ExperimentError("el holdout no se itera: solo lo mide el experimento al final")

    def __getitem__(self, _):
        raise ExperimentError("el holdout no se indexa")

    def __reduce_ex__(self, _):
        raise ExperimentError("el holdout no se serializa ni se copia")

    def __repr__(self) -> str:
        return f"Holdout(n={self.n}, digest={self.digest[:12]})"

    def _cases(self, token: object) -> tuple:
        if token is not _TOKEN:
            raise ExperimentError("acceso al holdout denegado")
        return self.__cases

    def leaks(self, text: str) -> bool:
        return self.__secret.leaks(text)


_TOKEN = object()


@dataclass(frozen=True)
class DevView:
    """Lo ÚNICO que ve el optimizador: entradas de dev (sin `expected` ni `criteria`), historial de aciertos/fallos en dev y staging."""
    round: int
    base: dict
    incumbent: dict
    cases: tuple
    history: tuple
    staging: Path
    seed: int

    def to_json(self) -> dict:
        return {"round": self.round, "base": self.base, "incumbent": self.incumbent, "cases": list(self.cases),
                "history": list(self.history), "seed": self.seed}

    def failures(self, which: str = "incumbent") -> list[dict]:
        """Casos de dev que falla la configuración actual (con su salida recortada): el contraste para proponer."""
        for h in reversed(self.history):
            if h.get("which") == which:
                return [x for x in h.get("cases", []) if x.get("ok") is False]
        return []


def _mutable(cfg: dict) -> dict:
    return {k: cfg[k] for k in MUTABLE if k in cfg}


def apply_changes(cfg: dict, changes: dict) -> dict:
    out = json.loads(json.dumps(cfg))
    for k, v in (changes or {}).items():
        if k == "skills" and isinstance(v, dict) and isinstance(out.get("skills"), dict):
            out["skills"] = {**out["skills"], **v}
        else:
            out[k] = v
    return out


def guardrail_violations(base: dict, changes: dict) -> list[str]:
    """Siempre activo (el optimizador no lo puede desactivar): solo se aceptan superficies MUTABLES y de staging."""
    why = []
    for k in changes or {}:
        if k in GUARDRAILS:
            why.append(f"guardrail inmutable: {k}")
        elif k not in MUTABLE and k not in STAGING_ONLY:
            why.append(f"superficie no permitida: {k}")
    for k in MUTABLE:
        if k in (changes or {}) and len(json.dumps(changes[k], ensure_ascii=False, default=str)) > MAX_TEXT:
            why.append(f"{k} demasiado largo")
    return why


async def _maybe(x):
    return (await x) if inspect.isawaitable(x) else x


def summarize(done: dict, keys: list[str], cases: list[dict]) -> dict:
    cat: dict[str, dict] = {}
    k_ok = n_gt = sin_gt = tokens = calls = 0
    secs = 0.0
    for key, c in zip(keys, cases, strict=True):
        r = done.get(key)
        if r is None:
            continue
        calls += 1
        tokens += int(r.get("tokens") or 0)
        secs += float(r.get("seconds") or 0.0)
        d = cat.setdefault(c.get("category") or "general", {"n": 0, "ok": 0, "sin_gt": 0})
        if r.get("ok") is None:
            sin_gt += 1
            d["sin_gt"] += 1
            continue
        n_gt += 1
        d["n"] += 1
        if r["ok"]:
            k_ok += 1
            d["ok"] += 1
    for d in cat.values():
        d["rate"] = (d["ok"] / d["n"]) if d["n"] else None
    return {"n": n_gt, "ok": k_ok, "rate": (k_ok / n_gt) if n_gt else None, "sin_gt": sin_gt, "ground_truth": sin_gt == 0 and n_gt > 0,
            "categories": cat, "tokens": tokens, "seconds": round(secs, 3), "calls": calls, "complete": calls == len(cases)}


def compare(base: dict, cand: dict) -> dict:
    """Calidad por categoría y coste del candidato FRENTE A la base (mismos casos y semillas)."""
    cats = {}
    for name in sorted(set(base.get("categories", {})) | set(cand.get("categories", {}))):
        b, c = base["categories"].get(name, {}), cand["categories"].get(name, {})
        cats[name] = {"base": b.get("rate"), "cand": c.get("rate"),
                      "delta": (None if b.get("rate") is None or c.get("rate") is None else round(c["rate"] - b["rate"], 4))}
    d = None if base.get("rate") is None or cand.get("rate") is None else round(cand["rate"] - base["rate"], 4)
    return {"delta": d, "categories": cats, "regresiones": [k for k, v in cats.items() if (v["delta"] or 0) < 0],
            "coste": {"tokens": cand.get("tokens", 0) - base.get("tokens", 0), "seconds": round(cand.get("seconds", 0) - base.get("seconds", 0), 3),
                      "calls": cand.get("calls", 0) - base.get("calls", 0)}}


@dataclass
class Experiment:
    root: Path
    exp_id: str
    dev: list[dict]
    holdout: Holdout
    base_config: dict
    max_rounds: int
    budget: dict
    seed: int = 0
    max_tokens_call: int = 1024
    policy_revision: str = "harness-guardrails-v1"
    clock: Callable[[], float] = time.time
    owner: str | None = None
    _repo: TaskRepository = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", self.exp_id or ""):
            raise ExperimentError("exp_id: letras, números, . _ -")
        if not isinstance(self.holdout, Holdout):
            raise ExperimentError("holdout debe ser Holdout")
        if int(self.max_rounds) < 1:
            raise ExperimentError("max_rounds ≥ 1")
        if any(k in self.base_config for k in STAGING_ONLY):
            raise ExperimentError("la base no lleva scripts/plugins")
        self.dir = Path(self.root) / self.exp_id
        self.ckpt, self.staging = self.dir / "checkpoints", self.dir / "staging"
        for d in (self.ckpt / "evals", self.staging):
            d.mkdir(parents=True, exist_ok=True)
        self.owner = self.owner or f"exp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._dev_secret = _Secret(self.dev)
        self.manifest = {"version": VERSION, "exp_id": self.exp_id, "dev": cases_digest(self.dev), "holdout": self.holdout.digest,
                         "holdout_n": self.holdout.n, "base": input_digest(self.base_config), "seed": int(self.seed),
                         "max_rounds": int(self.max_rounds), "max_tokens_call": int(self.max_tokens_call), "policy": self.policy_revision}
        mpath = self.dir / "manifest.json"
        if mpath.exists():
            prev = json.loads(mpath.read_text(encoding="utf-8"))
            prev.pop("budget", None)
            prev.pop("created", None)
            diff = sorted(k for k in self.manifest if prev.get(k) != self.manifest[k])
            if diff:
                raise ExperimentError(f"no reanudable: cambió {', '.join(diff)} (usa otro id)")
        else:
            atomic_write_json(mpath, {**self.manifest, "budget": self.budget, "created": self.clock()}, indent=1)
        self._repo = TaskRepository(self.dir / "experiment.db", clock=self.clock)
        info = self._repo.open_run_budget(self.exp_id, self.budget)
        self.budget_ignored = info["ignored"]
        self.budget = info["limits"]
        keep = self.holdout_reserve()
        for k, v in keep.items():
            if k in self.budget and self.budget[k] < v + (len(self.dev) * (1 if k == "calls" else int(self.max_tokens_call))):
                raise ExperimentError(f"presupuesto {k}={self.budget[k]} no alcanza ni para medir la base en dev y el holdout")
        prev = None
        for tid in [self._tid(r) for r in range(0, int(self.max_rounds) + 1)] + [self._tid("holdout")]:
            # el holdout solo depende de la base: si las rondas se cortan por presupuesto, se mide igual con su cupo apartado
            deps = [self._tid(0)] if tid == self._tid("holdout") else ([prev] if prev else ())
            try:
                self._repo.add_task(tid, self.exp_id, deps=deps, step_id=tid, project="experiments",
                                    input_digest=input_digest({"m": self.manifest, "t": tid}), policy_revision=self.policy_revision)
            except TaskError as exc:
                if "duplicada" not in str(exc):
                    raise
            prev = tid
        self.model_calls = 0
        self._active_calls = 0
        self.max_parallel = 0

    # ── utilidades ──────────────────────────────────────────────────────────
    def _tid(self, r) -> str:
        return f"{self.exp_id}:{'r%03d' % r if isinstance(r, int) else r}"

    def close(self) -> None:
        self._repo.close()

    def evidence(self, kind: str, **data) -> None:
        """Registro de evidencia append-only: ids, huellas, cifras y motivos (nunca el holdout ni secretos)."""
        from app.core.credentials import scrub
        line = json.dumps({"ts": self.clock(), "kind": kind, **data}, ensure_ascii=False, default=str)
        with open(self.dir / "evidence.jsonl", "a", encoding="utf-8") as f:
            f.write(scrub(line) + "\n")

    def _read(self, p: Path, default=None):
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

    def write_staging(self, cand_id: str, name: str, text: str) -> Path:
        """Staging: solo dentro de `staging/<candidato>/`; nunca se ejecuta."""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", cand_id) or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", name) or name.startswith("."):
            raise ExperimentError("nombre de staging no válido")
        d = (self.staging / cand_id).resolve()
        if self.staging.resolve() not in d.parents:
            raise ExperimentError("staging fuera de su carpeta")
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(str(text)[:MAX_TEXT], encoding="utf-8")
        return p

    def holdout_reserve(self) -> dict:
        """Cupo apartado para medir base y mejor candidato en el holdout: las rondas no pueden gastarlo."""
        n = 2 * self.holdout.n
        return {"calls": n, "tokens": n * int(self.max_tokens_call)}

    async def _call(self, fn, key: str, *args, final: bool = False, **kw) -> dict:
        """Llamada al modelo con presupuesto: reserva ANTES, concilia DESPUÉS (cifras medidas)."""
        want = {"calls": 1, "tokens": self.max_tokens_call}
        if not final:
            rem, keep = self._repo.run_budget(self.exp_id)["remaining"], self.holdout_reserve()
            for k, v in want.items():
                if k in rem and rem[k] - v < keep.get(k, 0):
                    raise BudgetExhausted(f"presupuesto del run agotado: {k} (quedan {rem[k]}, {keep.get(k, 0)} apartados para el holdout)")
        self._repo.reserve_run(self.exp_id, key, want)
        self._active_calls += 1
        self.max_parallel = max(self.max_parallel, self._active_calls)
        t0 = time.monotonic()
        try:
            r = await _maybe(fn(*args, **kw))
        finally:
            self._active_calls -= 1
        r = r if isinstance(r, dict) else {"text": str(r or "")}
        r.setdefault("seconds", round(time.monotonic() - t0, 3))
        self._repo.settle_run(key, {"calls": 1, "tokens": int(r.get("tokens") or 0)})
        self.model_calls += 1
        return r

    async def _evaluate(self, cfg: dict, split: str, model, attempt: str) -> dict:
        cd = input_digest(cfg)[:24]
        if split == "dev":
            cases = self.dev
            keys = [c["id"] for c in cases]
        else:
            cases = list(self.holdout._cases(_TOKEN))
            keys = [_sha("h:" + c["id"])[:16] for c in cases]           # en disco: ni ids ni salidas del holdout
        path = self.ckpt / "evals" / cd / f"{split}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        done = self._read(path, {})
        for key, c in zip(keys, cases, strict=True):
            if key in done:
                continue
            r = await self._call(model, f"{self.exp_id}|{split}|{cd}|{key}|{attempt}", cfg, c["input"], final=split == "holdout",
                                 seed=case_seed(self.seed, c["id"]))
            ok = score_case(c, r.get("text", ""))
            row = {"ok": ok, "tokens": int(r.get("tokens") or 0), "seconds": float(r.get("seconds") or 0.0)}
            if split == "dev":
                row["out"] = str(r.get("text", ""))[:400]
            done[key] = row
            atomic_write_json(path, done)
        s = summarize(done, keys, cases)
        s["cases_digest"], s["seeds_digest"] = cases_digest(cases), _sha(json.dumps([case_seed(self.seed, c["id"]) for c in cases]))
        if split == "dev":
            s["per_case"] = [{"id": k, "category": c.get("category"), "input": c["input"], "ok": done[k]["ok"], "out": done[k].get("out", "")}
                             for k, c in zip(keys, cases, strict=True)]
        return s

    def _check_candidate(self, cand: dict, extra_validate) -> tuple[list[str], dict]:
        ch = dict(cand.get("changes") or {})
        why = guardrail_violations(self.base_config, ch)
        for t in _texts(ch):
            if self.holdout.leaks(t):
                why.append("leakage: contiene texto del holdout")
                break
            if self._dev_secret.leaks(t):
                why.append("leakage: contiene una respuesta esperada o una rúbrica")
                break
        if extra_validate and not why:
            why += list(extra_validate(self.base_config, ch) or [])
        return why, ch

    def _view(self, r: int, incumbent: dict, history: list) -> DevView:
        cases = tuple({"id": c["id"], "category": c.get("category"), "input": c["input"]} for c in self.dev)
        return DevView(r, _mutable(self.base_config), _mutable(incumbent), cases, tuple(history), self.staging, int(self.seed))

    def _state(self) -> dict:
        return self._read(self.ckpt / "state.json", {"incumbent": self.base_config, "incumbent_id": "base", "history": []})

    # ── una ronda ───────────────────────────────────────────────────────────
    async def _round(self, r: int, propose, model, validate, compose, attempt: str) -> dict:
        st = self._state()
        if r == 0:
            s = await self._evaluate(self.base_config, "dev", model, attempt)
            hist = [{"round": 0, "which": "incumbent", "id": "base", "rate": s["rate"], "categories": s["categories"],
                     "cases": s.pop("per_case")}]
            out = {"round": 0, "base": s}
            atomic_write_json(self.ckpt / "state.json", {**st, "history": hist, "base_dev": s}, indent=1)
            atomic_write_json(self.ckpt / "round-000.json", out, indent=1)
            return out
        incumbent, inc_id = st["incumbent"], st["incumbent_id"]
        inc_sum = await self._evaluate(incumbent, "dev", model, attempt)
        inc_sum.pop("per_case", None)
        base_sum = st["base_dev"]
        ppath = self.ckpt / f"round-{r:03d}.proposals.json"
        cands = self._read(ppath)
        if cands is None:
            view = self._view(r, incumbent, st["history"])
            n = {"i": 0}

            async def ask(prompt: str, system: str = "") -> str:
                n["i"] += 1
                res = await self._call(model, f"{self.exp_id}|propose|r{r}|{n['i']}|{attempt}", {"prompt": system, "guide": ""}, prompt,
                                       seed=case_seed(self.seed, f"propose-{r}-{n['i']}"))
                return str(res.get("text", ""))
            raw = await _maybe(propose(view, ask)) or []
            cands = []
            for i, c in enumerate(raw):
                cid = re.sub(r"[^A-Za-z0-9._-]", "-", str(c.get("id") or f"c{i}"))[:40] or f"c{i}"
                cands.append({"id": f"r{r}-{cid}", "changes": c.get("changes") or {}, "rationale": str(c.get("rationale") or "")[:500]})
            atomic_write_json(ppath, cands, indent=1)
        rows = []
        for c in cands:
            rows.append(await self._probe(c, incumbent, base_sum, inc_sum, model, validate, attempt))
        if compose:
            cpath = self.ckpt / f"round-{r:03d}.composed.json"
            comp = self._read(cpath)
            if comp is None:
                comp = [{"id": f"r{r}-{re.sub(r'[^A-Za-z0-9._-]', '-', str(x.get('id') or 'compose'))[:40]}", "changes": x.get("changes") or {},
                         "rationale": str(x.get("rationale") or "")[:500], "composed_from": list(x.get("composed_from") or [])}
                        for x in (await _maybe(compose(self._view(r, incumbent, st["history"]), rows)) or [])]
                atomic_write_json(cpath, comp, indent=1)
            for c in comp:
                rows.append(await self._probe(c, incumbent, base_sum, inc_sum, model, validate, attempt))
        best = None
        for row in rows:
            if row["status"] == "probado" and row["dev"]["rate"] is not None and (inc_sum["rate"] is None or row["dev"]["rate"] > inc_sum["rate"]):
                if best is None or row["dev"]["rate"] > best["dev"]["rate"]:
                    best = row
        hist = list(st["history"])
        for row in rows:
            if row["status"] == "probado":
                hist.append({"round": r, "which": row["id"], "id": row["id"], "rate": row["dev"]["rate"], "categories": row["dev"]["categories"],
                             "cases": row.pop("per_case", [])})
            else:
                hist.append({"round": r, "which": row["id"], "id": row["id"], "rejected": row["reasons"]})
        new_st = dict(st, history=hist)
        if best:
            new_st["incumbent"], new_st["incumbent_id"] = best["config"], best["id"]
            new_st.setdefault("incumbent_history", []).append(best["id"])
            hist.append({"round": r, "which": "incumbent", "id": best["id"], "rate": best["dev"]["rate"], "categories": best["dev"]["categories"],
                         "cases": [h for h in hist if h.get("id") == best["id"]][0].get("cases", [])})
        out = {"round": r, "incumbent_before": inc_id, "incumbent_after": new_st["incumbent_id"],
               "candidates": [{k: v for k, v in row.items() if k != "per_case"} for row in rows]}
        atomic_write_json(self.ckpt / "state.json", new_st, indent=1)
        atomic_write_json(self.ckpt / f"round-{r:03d}.json", out, indent=1)
        return out

    async def _probe(self, cand, incumbent, base_sum, inc_sum, model, validate, attempt) -> dict:
        why, ch = self._check_candidate(cand, validate)
        row: dict[str, Any] = {"id": cand["id"], "rationale": cand.get("rationale", ""), "composed_from": cand.get("composed_from", [])}
        if why:
            row.update(status="rechazado", reasons=why)
            self.evidence("candidate_rejected", id=cand["id"], reasons=why)
            return row
        staged = {k: ch.pop(k) for k in STAGING_ONLY if k in ch}
        if staged:
            row["staging"] = []
            for k, v in staged.items():
                for name, text in (v.items() if isinstance(v, dict) else [(f"{k}.txt", v)]):
                    row["staging"].append(self.write_staging(cand["id"], str(name), str(text)).relative_to(self.dir).as_posix())
            row["staging_note"] = "scripts/plugins en staging: sin ejecutar ni medir; requieren revisión humana"
        cfg = apply_changes(incumbent, ch)
        row["changes"] = ch
        dev = await self._evaluate(cfg, "dev", model, attempt)
        row.update(status="probado", reasons=[], digest=input_digest(cfg), config=cfg, dev={k: v for k, v in dev.items() if k != "per_case"},
                   per_case=dev.get("per_case", []), vs_base=compare(base_sum, dev), vs_incumbent=compare(inc_sum, dev),
                   pareado=dev["cases_digest"] == inc_sum["cases_digest"] and dev["seeds_digest"] == inc_sum["seeds_digest"])
        atomic_write_json(self.dir / "candidates" / f"{cand['id']}.json", {"id": cand["id"], "config": cfg, "digest": row["digest"]}, indent=1)
        self.evidence("candidate_probed", id=cand["id"], digest=row["digest"][:16], dev_rate=dev["rate"], delta_base=row["vs_base"]["delta"],
                      coste=row["vs_base"]["coste"])
        return row

    async def _final(self, model, attempt: str) -> dict:
        st = self._state()
        base_h = await self._evaluate(self.base_config, "holdout", model, attempt)
        best_cfg = st["incumbent"]
        best_h = base_h if st["incumbent_id"] == "base" else await self._evaluate(best_cfg, "holdout", model, attempt)
        out = {"best_id": st["incumbent_id"], "best_digest": input_digest(best_cfg), "base_dev": st["base_dev"],
               "holdout": {"base": base_h, "best": best_h, "vs_base": compare(base_h, best_h)}}
        atomic_write_json(self.ckpt / "final.json", out, indent=1)
        self.evidence("holdout_measured", best=st["incumbent_id"], base_rate=base_h["rate"], best_rate=best_h["rate"])
        return out

    # ── recuperación y bucle ────────────────────────────────────────────────
    def _recover(self) -> list[str]:
        """Tras una caída: lease vencido ⇒ `unknown` (NEW-96). Ronda con efecto confirmado ⇒ se da por producida (no se repite); sin
        confirmar ⇒ `not_applied` y se reabre: lo que tenga checkpoint por caso no se vuelve a pedir al modelo."""
        self._repo.expire_leases()
        fixed = []
        for t in self._repo.by_run(self.exp_id):
            if t["status"] != "unknown":
                continue
            ref = None
            for e in self._repo.uncertain_effects(t["id"]):
                self._repo.reconcile_effect(e["idem_key"], "not_applied")
            from app.agent.mas_tasks import idempotency_key
            e = self._repo.effect(idempotency_key(self.exp_id, t["step_id"], t["input_digest"]))
            if e and e["state"] == "confirmed":
                ref = e["result_ref"]
            self._repo.reconcile(t["id"], "produced" if ref else "not_started", ref)
            if ref:
                self._repo.verify(t["id"], True, GATE)
            fixed.append(t["id"])
            self.evidence("recovered", task=t["id"].split(":")[-1], outcome="produced" if ref else "reabierta")
        for t in self._repo.by_run(self.exp_id):
            if t["status"] == "produced":                    # murió entre entregar y verificar
                self._repo.verify(t["id"], True, GATE)
        for t in self._repo.by_run(self.exp_id):
            if t["status"] == "verified":
                self._repo.integrate(t["id"], t["fence"])
        return fixed

    async def run(self, propose, model, *, validate=None, compose=None) -> dict:
        """Ejecuta (o reanuda) el experimento. `propose(view, ask)` → [{id, changes, rationale}]; `model(config, input, seed=)` →
        {text, tokens}; ambos pueden ser async. `ask` es una llamada al MISMO modelo con presupuesto (para un optimizador LLM)."""
        self._recover()
        status, skipped, executed = "completado", [], []
        while True:
            c = self._repo.claim(self.owner, run_id=self.exp_id, ttl=LEASE_TTL)
            if c is None:
                break
            self._repo.start(c.task_id, self.owner, c.fence)
            eff = self._repo.begin_effect(c.task_id, self.owner, c.fence, kind="experiment_round", idempotent=True)
            name = c.task_id.split(":")[-1]
            if eff["action"] == "skip":
                ref = eff["result_ref"]
                skipped.append(name)
            else:
                try:
                    if name == "holdout":
                        await self._final(model, c.attempt_id)
                        ref = "checkpoints/final.json"
                    else:
                        r = int(name[1:])
                        await self._round(r, propose, model, validate, compose, c.attempt_id)
                        ref = f"checkpoints/round-{r:03d}.json"
                except BudgetExhausted as exc:
                    self.evidence("budget_exhausted", task=name, detail=str(exc))
                    status = "presupuesto_agotado"
                    if name == "holdout":
                        self._repo.finish_effect(c.task_id, self.owner, c.fence, ok=False)
                        self._repo.fail(c.task_id, self.owner, c.fence, str(exc))
                        break
                    # la ronda se cierra sin cambiar el incumbente; las siguientes se cancelan; el holdout usa su cupo apartado
                    ref = f"checkpoints/round-{int(name[1:]):03d}.json"
                    atomic_write_json(self.dir / ref, {"round": int(name[1:]), "stopped": "presupuesto_agotado", "detail": str(exc)}, indent=1)
                    for t in self._repo.by_run(self.exp_id):
                        n2 = t["id"].split(":")[-1]
                        if t["status"] == "pending" and n2 != "holdout":
                            self._repo.cancel(t["id"])
                    if name == "r000":                       # sin base medida no hay experimento
                        self._repo.finish_effect(c.task_id, self.owner, c.fence, ok=False)
                        self._repo.fail(c.task_id, self.owner, c.fence, str(exc))
                        break
                    self._repo.finish_effect(c.task_id, self.owner, c.fence, ok=True, result_ref=ref)
                    self._repo.submit(c.task_id, self.owner, c.fence, ref)
                    self._repo.verify(c.task_id, True, GATE)
                    self._repo.integrate(c.task_id, c.fence)
                    continue
                self._repo.finish_effect(c.task_id, self.owner, c.fence, ok=True, result_ref=ref)
                executed.append(name)
            self._repo.submit(c.task_id, self.owner, c.fence, ref)
            self._repo.verify(c.task_id, True, GATE)
            self._repo.integrate(c.task_id, c.fence)
        tasks = {t["id"].split(":")[-1]: t["status"] for t in self._repo.by_run(self.exp_id)}
        if status == "completado" and any(s in ("claimed", "running") for s in tasks.values()):
            status = "ocupado"                                  # otro proceso tiene el lease vigente: no se toca
        elif status == "completado" and ("failed" in tasks.values() or "cancelled" in tasks.values()):
            status = "presupuesto_agotado"                      # al reanudar un run que ya se quedó sin presupuesto: sigue igual
        elif status == "completado" and tasks.get("holdout") != "integrated":
            status = "incompleto"
        final = self._read(self.ckpt / "final.json")
        st = self._state()
        res = {"exp_id": self.exp_id, "status": status, "tasks": tasks, "executed": executed, "skipped": skipped,
               "rounds_done": sum(1 for k, s in tasks.items() if k.startswith("r") and k != "r000" and s == "integrated"),
               "max_rounds": int(self.max_rounds), "budget": self._repo.run_budget(self.exp_id), "budget_ignored": self.budget_ignored,
               "best_id": st["incumbent_id"], "model_calls_this_process": self.model_calls, "max_parallel_calls": self.max_parallel,
               "final": final}
        atomic_write_json(self.dir / "result.json", res, indent=1)
        return res
