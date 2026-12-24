"""skills/curation.py — NEW-115: curación y presupuesto del índice de skills (capa ⑤, `SkillRegistry.metadata_block`).

  · **Presupuesto**: tokens del índice de nivel 1 (solo las líneas «- id: descripción» de las skills que el modelo puede lanzar;
    la cabecera es fija) y **tope** de skills creadas automáticamente (`max_auto`, referencia externa 10; calibrable aquí, sin
    medición propia aún). El bucle del agente pasa `index_tokens` a `metadata_block(max_tokens=…)`: el índice nunca lo supera.
  · **Puntuación** determinista por uso (activaciones), éxito (aciertos frente a fallos + correcciones, que pesan más), coste en
    tokens (línea del índice y cuerpo) y antigüedad (último uso; sin uso, la fecha del SKILL.md). Fuente: `skills/usage.py`.
  · **Curación** (`curate`), solo sobre skills CREADAS AUTOMÁTICAMENTE (origen `runs`/`conversation`/`learned`) y NO fijadas:
    1) fusiona duplicados (mismo procedimiento o descripción casi igual) en la de más valor, añadiendo los ejemplos de activación
       de las otras (no se pierde ninguno); 2) si se supera el tope, archiva las de menor valor; 3) si el índice supera el
       presupuesto, archiva las de menor valor que estén en él (solo si así se llega: si lo fijo ya lo supera, solo avisa). Las fijadas, las escritas a mano y las de fábrica/plugins NUNCA
       se archivan solas. Se ejecuta al superar `min_learned` skills aprendidas (o el presupuesto), o cuando la persona lo pide.
  · **Archivar** = MOVER la carpeta a `<datos>/skills_archive/<id>-<fecha>/` (con su registro de origen): reversible, nada se
    borra. `restore` la devuelve tal cual. Cada pasada deja un informe: qué se archivó o fusionó, por qué y con qué puntuación.
"""
from __future__ import annotations

import math
import re
import shutil
import threading
import time
from pathlib import Path

FILE = "skill_curation.json"
ARCHIVE_DIR = "skills_archive"
DEFAULTS = {"max_auto": 10, "index_tokens": 800, "min_learned": 3}
LIMITS = {"max_auto": (1, 200), "index_tokens": (100, 20000), "min_learned": (0, 200)}
AUTO_ORIGINS = frozenset({"runs", "conversation", "learned"})
TOKENS_PER_SKILL = 100
DUP_JACCARD = 0.8
MAX_REPORTS = 20
_LOCK = threading.RLock()
_TICK = re.compile(r"`([a-z][a-z0-9_]{1,59})`")
_WORD = re.compile(r"[a-záéíóúñü0-9]{3,}", re.I)


class CurationError(Exception):
    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _est(text: str) -> int:
    return math.ceil(len(text or "") / 4)


def is_auto(sk, origins: dict | None = None) -> bool:
    """Creada automáticamente (aprendida). Una skill del usuario sin ese origen está escrita a mano."""
    if not getattr(sk, "user_created", False):
        return False
    o = str((sk.metadata or {}).get("andromeda-origin", "")).lower()
    return o in AUTO_ORIGINS or str(((origins or {}).get(sk.id) or {}).get("origin", "")).lower() in AUTO_ORIGINS


def index_line(sk, tokens_per_skill: int = TOKENS_PER_SKILL) -> str:
    """La línea que la skill ocupa en el índice (mismo recorte que `metadata_block`)."""
    linea, tope = f"- {sk.id}: {sk.description}", tokens_per_skill * 4
    return linea if len(linea) <= tope else linea[:tope - 1].rstrip() + "…"


def in_index(sk) -> bool:
    from app.skills.policy import model_may_invoke
    return model_may_invoke(sk)


def index_tokens(reg, exclude=()) -> int:
    """Tokens estimados de las líneas del índice completo (sin tope de nº de skills), sin las de `exclude`."""
    ex = set(exclude or ())
    return sum(_est(index_line(s)) for i, s in sorted((reg.skills or {}).items()) if i not in ex and in_index(s))


def _tools(sk) -> tuple:
    from app.skills import repair
    proc = repair.section(sk.body or "", "Procedimiento") or ""
    return tuple(dict.fromkeys(_TICK.findall(proc)))


def examples(body: str) -> list[str]:
    """Ejemplos de activación: viñetas de «Cuándo usar» antes de «No usar para»."""
    from app.skills import repair
    sec = repair.section(body or "", "Cuándo usar") or ""
    sec = re.split(r"(?im)^\s*no usar para", sec)[0]
    return [ln.strip() for ln in sec.splitlines() if ln.strip().startswith("- ")]


def _words(t: str) -> set:
    return {w.lower() for w in _WORD.findall(t or "")}


def score(sk, u: dict | None, now: float) -> dict:
    """Valor de una skill (más alto = más útil). Determinista; `parts` explica de dónde sale."""
    from app.skills import spec
    from app.skills.trial import CORRECTION_WEIGHT
    u = u or {}
    uses = int(u.get("activations") or 0)
    ok, fail, corr = int(u.get("ok") or 0), int(u.get("fail") or 0), int(u.get("corrections") or 0)
    success = (ok + 1) / (ok + fail + corr * CORRECTION_WEIGHT + 2)
    rating = ((u["rating_sum"] / u["rating_n"]) - 1) / 4 if u.get("rating_n") else 0.5
    ref = u.get("last_used") or u.get("first_seen")
    if not ref:
        try:
            ref = Path(sk.path).stat().st_mtime
        except (OSError, TypeError):
            ref = now
    days = max(0.0, (now - float(ref)) / 86400)
    recency = 0.5 ** (days / 30)
    cost = _est(index_line(sk)) + spec.est_tokens(sk.body or "") * 0.1
    value = math.log1p(uses) * success + 0.5 * recency + 0.25 * rating - cost / 1000
    return {"value": round(value, 4), "parts": {"uses": uses, "success": round(success, 3), "rating": round(rating, 3),
                                                "days_since_use": round(days, 1), "cost_tokens": round(cost, 1)}}


class Curator:
    def __init__(self, data_dir: Path | str, now=time.time):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / FILE
        self.archive_root = self.data_dir / ARCHIVE_DIR
        self._now = now

    def _load(self) -> dict:
        import json
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        d.setdefault("config", {})
        d.setdefault("archive", [])
        d.setdefault("reports", [])
        return d

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.data_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, d, ensure_ascii=False)

    # ── configuración ───────────────────────────────────────────────────────────────────────────────────────────────
    def config(self) -> dict:
        c = dict(DEFAULTS)
        for k, v in (self._load()["config"] or {}).items():
            if k in DEFAULTS and isinstance(v, int) and not isinstance(v, bool):
                c[k] = v
        return c

    def set_config(self, **kw) -> dict:
        with _LOCK:
            d = self._load()
            for k, v in kw.items():
                if k not in DEFAULTS or v is None:
                    continue
                if not isinstance(v, int) or isinstance(v, bool) or not (LIMITS[k][0] <= v <= LIMITS[k][1]):
                    raise CurationError("err.learn_quality")
                d["config"][k] = v
            self._save(d)
        return self.config()

    def archive_list(self) -> list[dict]:
        return list(self._load()["archive"])

    # ── archivar / restaurar ────────────────────────────────────────────────────────────────────────────────────────
    def _archive(self, d: dict, reg, sid: str, reason: str, sc: dict | None) -> dict:
        from app.skills.loader import _read_origins, _write_origin
        base = Path(reg.user_skills_dir)
        src = base / sid
        stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(self._now())) + f"-{int(self._now() * 1000) % 1000:03d}"
        dst = self.archive_root / f"{sid}-{stamp}"
        n = 2
        while dst.exists():
            dst, n = self.archive_root / f"{sid}-{stamp}-{n}", n + 1
        self.archive_root.mkdir(parents=True, exist_ok=True)
        origin = _read_origins(base).get(sid)
        shutil.move(str(src), str(dst))                  # mover (misma unidad: renombrar). Nada se borra
        _write_origin(base, sid, None)
        e = {"entry": dst.name, "skill_id": sid, "ts": self._now(), "reason": reason, "score": (sc or {}).get("value"),
             "parts": (sc or {}).get("parts"), "origin": origin, "restored": None}
        d["archive"].append(e)
        self._save(d)                                    # cada movimiento queda registrado en el acto
        return e

    def restore(self, reg, entry: str) -> dict:
        from app.skills.loader import _write_origin
        with _LOCK:
            d = self._load()
            e = next((x for x in d["archive"] if x.get("entry") == entry and not x.get("restored")), None)
            src = self.archive_root / str(entry)
            if e is None or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", str(entry)) or not src.is_dir():
                raise CurationError("err.learn_not_found")
            dst = Path(reg.user_skills_dir) / e["skill_id"]
            if dst.exists():
                raise CurationError("err.learn_state")         # ya hay otra con ese nombre: no se pisa
            Path(reg.user_skills_dir).mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            if e.get("origin"):
                _write_origin(Path(reg.user_skills_dir), e["skill_id"], e["origin"])
            e["restored"] = self._now()
            self._save(d)
        reg.reload()
        return e

    # ── curación ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _duplicates(self, learned: list) -> list[list]:
        groups: list[list] = []
        for sk in sorted(learned, key=lambda s: s.id):
            t, w = _tools(sk), _words(sk.description)
            for g in groups:
                o = g[0]
                ot, ow = _tools(o), _words(o.description)
                jac = len(w & ow) / max(1, len(w | ow))
                if (len(t) >= 2 and t == ot) or jac >= DUP_JACCARD:
                    g.append(sk)
                    break
            else:
                groups.append([sk])
        return [g for g in groups if len(g) > 1]

    def _merge(self, reg, keep, others: list) -> int:
        from app.skills import repair
        have = examples(keep.body)
        nuevos = [x for o in others for x in examples(o.body) if x not in have]
        nuevos = list(dict.fromkeys(nuevos))
        trig = " ".join(dict.fromkeys(" ".join([keep.triggers or ""] + [o.triggers or "" for o in others]).split()))
        if not nuevos and trig == (keep.triggers or ""):
            return 0
        body = keep.body
        if nuevos and have:                              # justo detrás del último ejemplo (antes de «No usar para»)
            i = body.find(have[-1])
            fin = body.find("\n", i)
            fin = len(body) if fin < 0 else fin
            body = body[:fin] + "\n" + "\n".join(nuevos) + body[fin:]
        elif nuevos:
            body = repair._add_to_section(body, "Cuándo usar", "\n".join(nuevos))
        meta = {k: v for k, v in (keep.metadata or {}).items() if k not in ("andromeda-triggers", "andromeda-review")}
        reg.save_user_skill(keep.id, keep.id, keep.description, body, triggers=trig, extra_meta=meta)
        return len(nuevos)

    def curate(self, reg, usage=None, *, apply: bool = True, force: bool = False) -> dict:
        from app.skills.loader import _read_origins
        cfg = self.config()
        now = self._now()
        pins = usage.pins() if usage is not None else set()
        stats = (usage.view()["skills"] if usage is not None else {}) or {}
        origins = _read_origins(reg.user_skills_dir) if getattr(reg, "user_skills_dir", None) else {}
        skills = dict(reg.skills or {})
        learned = [s for s in skills.values() if is_auto(s, origins)]
        before = index_tokens(reg)
        rep = {"ts": now, "applied": bool(apply), "ran": True, "budget": cfg["index_tokens"], "max_auto": cfg["max_auto"],
               "min_learned": cfg["min_learned"], "index_tokens_before": before, "learned_before": len(learned),
               "archived": [], "merged": [], "protected": [], "warnings": []}
        if not force and len(learned) < cfg["min_learned"] and before <= cfg["index_tokens"] and len(learned) <= cfg["max_auto"]:
            rep.update(ran=False, reason="below_min", index_tokens_after=before, learned_after=len(learned))
            return rep
        scores = {s.id: score(s, stats.get(s.id), now) for s in skills.values()}
        rep["protected"] = [{"skill_id": s.id, "reason": "pinned" if s.id in pins else "hand_written"}
                            for s in skills.values() if s.user_created and (s.id in pins or not is_auto(s, origins))]
        gone: set[str] = set()
        with _LOCK:
            d = self._load()

            def archive(sid: str, reason: str) -> None:
                gone.add(sid)
                if apply:
                    rep["archived"].append(self._archive(d, reg, sid, reason, scores.get(sid)))
                else:
                    rep["archived"].append({"skill_id": sid, "reason": reason, "score": scores[sid]["value"], "parts": scores[sid]["parts"]})

            # 1) duplicados → fusionar en la de más valor (no se pierden ejemplos de activación)
            for g in self._duplicates(learned):
                ids = [s.id for s in g]
                if any(i in pins for i in ids):
                    rep["warnings"].append({"kind": "duplicate_with_pinned", "skills": ids})
                    continue
                keep = max(g, key=lambda s: (scores[s.id]["value"], s.id))
                others = [s for s in g if s.id != keep.id]
                added = self._merge(reg, keep, others) if apply else len(
                    [x for o in others for x in examples(o.body) if x not in examples(keep.body)])
                rep["merged"].append({"into": keep.id, "from": [o.id for o in others], "examples_added": added})
                for o in others:
                    archive(o.id, f"duplicada de «{keep.id}»: sus ejemplos de activación se fusionaron allí")
            # 2) tope de creadas automáticamente
            removable = sorted((s for s in learned if s.id not in pins and s.id not in gone), key=lambda s: (scores[s.id]["value"], s.id))
            vivas = [s for s in learned if s.id not in gone]
            while len(vivas) > cfg["max_auto"] and removable:
                s = removable.pop(0)
                archive(s.id, f"supera el tope de {cfg['max_auto']} skills creadas automáticamente; es la de menor valor "
                              f"({scores[s.id]['value']})")
                vivas = [x for x in vivas if x.id != s.id]
            if len(vivas) > cfg["max_auto"]:
                rep["warnings"].append({"kind": "over_cap_only_pinned", "count": len(vivas)})
            # 3) presupuesto del índice. Si ni archivando TODAS las aprendidas se llegaría (lo fijo —fábrica, plugins, a mano,
            #    fijadas— ya lo supera), no se archiva nada por presupuesto: se informa (archivarlas no serviría de nada).
            cand_all = {s.id for s in removable if in_index(s)}
            if index_tokens(reg, gone) > cfg["index_tokens"] and index_tokens(reg, gone | cand_all) > cfg["index_tokens"]:
                rep["warnings"].append({"kind": "over_budget_protected", "index_tokens": index_tokens(reg, gone),
                                        "protected_tokens": index_tokens(reg, gone | cand_all)})
            while index_tokens(reg, gone) > cfg["index_tokens"] >= index_tokens(reg, gone | cand_all):
                cand = [s for s in removable if in_index(s) and s.id not in gone]
                if not cand:
                    break
                s = cand[0]
                removable.remove(s)
                archive(s.id, f"el índice ({index_tokens(reg, gone)} tokens) supera el presupuesto de {cfg['index_tokens']}; "
                              f"es la de menor valor ({scores[s.id]['value']})")
            if apply:
                d["reports"] = (d["reports"] + [{k: v for k, v in rep.items() if k != "protected"}])[-MAX_REPORTS:]
                self._save(d)
        if apply and (gone or rep["merged"]):
            reg.reload()
        rep["index_tokens_after"] = index_tokens(reg) if apply else index_tokens(reg, gone)
        rep["learned_after"] = len(learned) - len(gone)
        return rep

    def should_run(self, reg) -> bool:
        """Tras aprender una skill: ¿toca curar? (se supera el mínimo de aprendidas y el tope o el presupuesto)."""
        from app.skills.loader import _read_origins
        cfg = self.config()
        origins = _read_origins(reg.user_skills_dir) if getattr(reg, "user_skills_dir", None) else {}
        n = sum(1 for s in (reg.skills or {}).values() if is_auto(s, origins))
        return n >= cfg["min_learned"] and (n > cfg["max_auto"] or index_tokens(reg) > cfg["index_tokens"])
