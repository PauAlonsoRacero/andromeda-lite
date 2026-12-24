"""core/m12_runtime.py — Maestro 12, ejecución y herramientas (AND-199, 200, 201, 208, 216, 238, 252, 253, 260, 266, 267, 269, 272, 210, 268).
Solo stdlib. Piezas puras; el cableado al bucle, al servidor y a la UI queda pendiente (ver PROGRESS)."""
from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import re
import time
from collections import OrderedDict


# ── AND-199: cola priorizada sobre un slot ───────────────────────────────────────────────────────────
class SlotQueue:
    """Un slot. `interactive` expulsa a `background` (cancel inyectado; sin efectos: la de fondo reintenta o se reanuda)."""
    def __init__(self, cancel):
        self.cancel, self.running, self.waiting, self.trace = cancel, None, [], []

    def submit(self, job: dict) -> str:
        if self.running is None:
            self.running = job; self.trace.append(("start", job["id"])); return "running"
        if job["prio"] == "interactive" and self.running["prio"] == "background":
            old = self.running
            self.cancel(old["id"]); self.trace.append(("evict", old["id"]))
            if old.get("on_evict", "retry") != "drop":
                self.waiting.append(old)
            self.running = job; self.trace.append(("start", job["id"])); return "running"
        self.waiting.append(job); return "queued"

    def done(self) -> None:
        self.running = None
        self.waiting.sort(key=lambda j: j["prio"] != "interactive")
        if self.waiting:
            self.running = self.waiting.pop(0); self.trace.append(("start", self.running["id"]))


# ── AND-200: compresión estructural reversible ──────────────────────────────────────────────────────
def compress_json_array(arr: list, keep_edges: int = 3, is_error=lambda x: isinstance(x, dict) and (x.get("error") or x.get("status") in ("error", "failed"))) -> dict:
    if len(arr) <= keep_edges * 2 + 3:
        return {"compressed": arr, "pointer": None}
    keep = set(range(keep_edges)) | set(range(len(arr) - keep_edges, len(arr))) | {i for i, x in enumerate(arr) if is_error(x)}
    nums = [(i, x) for i, x in enumerate(arr) if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if len(nums) > 10:
        m = sum(x for _, x in nums) / len(nums)
        sd = (sum((x - m) ** 2 for _, x in nums) / len(nums)) ** 0.5 or 1
        keep |= {i for i, x in nums if abs(x - m) > 3 * sd}
    ptr = hashlib.sha256(json.dumps(arr, sort_keys=True, default=str).encode()).hexdigest()[:16]
    out = [arr[i] for i in sorted(keep)]
    return {"compressed": out + [{"_omitidos": len(arr) - len(out), "_puntero": ptr}], "pointer": ptr, "original": arr}


def compress_new_only(prefix_text: str, new_text: str, compress) -> str:
    """El prefijo previo queda IDÉNTICO (caché KV); solo se comprimen bytes nuevos."""
    return prefix_text + compress(new_text)


# ── AND-201: brevedad con grupo de control ────────────────────────────────────────────────────────────
def brevity_group(conv_id: str, control_pct: int = 10) -> str:
    return "control" if int(hashlib.sha256(conv_id.encode()).hexdigest(), 16) % 100 < control_pct else "nota"


def brevity_report(rows: list[dict]) -> dict:
    g = {"control": [], "nota": []}
    for r in rows:
        g[r["group"]].append(r["tokens"])
    if not g["control"] or not g["nota"]:
        return {"label": "estimado", "note": "sin grupo de control: no atribuir cifras"}
    mc, mn = sum(g["control"]) / len(g["control"]), sum(g["nota"]) / len(g["nota"])
    return {"label": "medido", "control": mc, "nota": mn, "saving": 1 - mn / mc if mc else 0.0, "n": (len(g["control"]), len(g["nota"]))}


class BrevityLevel:
    def __init__(self, level: str): self._lvl = level
    def get(self, conversation_started: bool, wanted: str | None = None) -> str:
        if wanted and not conversation_started:
            self._lvl = wanted
        return self._lvl                                   # no cambia a mitad de conversación


# ── AND-208: guiar un turno en curso ──────────────────────────────────────────────────────────────────
class SteerQueue:
    def __init__(self): self.q, self.history, self.writing = [], [], False
    def add(self, text: str) -> str:
        i = f"s{len(self.q) + len(self.history) + 1}"; self.q.append({"id": i, "text": text}); return i
    def at_safe_boundary(self) -> list[dict]:
        if self.writing:
            return []                                      # nunca en medio de una escritura
        out, self.q = self.q, []
        self.history += [{**o, "at": time.time(), "ack": None} for o in out]
        return [{"role": "user", "content": o["text"], "steer_id": o["id"]} for o in out]


# ── AND-216: servidor auxiliar con LRU y presupuesto ────────────────────────────────────────────────────
class AuxModels:
    def __init__(self, budget_mb: int, sizes: dict[str, int]):
        self.budget, self.sizes, self.loaded, self.inflight, self.peak = budget_mb, sizes, OrderedDict(), {}, 0

    def use(self, name: str):
        if name in self.loaded:
            self.loaded.move_to_end(name)
        else:
            while sum(self.sizes[n] for n in self.loaded) + self.sizes[name] > self.budget:
                victim = next((n for n in self.loaded if not self.inflight.get(n)), None)
                if victim is None:
                    raise MemoryError("todos los modelos están en uso")
                del self.loaded[victim]
            self.loaded[name] = True
        self.peak = max(self.peak, sum(self.sizes[n] for n in self.loaded))
        return name


# ── AND-238: autoinforme del agente atascado ────────────────────────────────────────────────────────────
_SECRET = re.compile(r"(sk-[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._-]{16,}|AKIA[0-9A-Z]{16}|password\s*[=:]\s*\S+)", re.I)
REASONS = ("bucle", "credencial_rota", "falta_contexto", "peticion_imposible")


def agent_report(reason: str, detail: str, session: list) -> dict:
    rep = {"tool": "report", "reason": reason if reason in REASONS else "otro", "detail": _SECRET.sub("[SECRETO]", detail)}
    session.append(rep)
    return rep


def policy_allows(tool: str, policy_verdict: str) -> bool:
    return True if tool == "report" else policy_verdict != "deny"


# ── AND-252: estimador de ajuste de modelo al hardware ─────────────────────────────────────────────────────
def estimate_fit(params_b: float, bits: float, ctx: int, *, layers: int, kv_heads: int, head_dim: int, hw: dict, active_params_b: float | None = None, margin_gb: float = 1.0) -> dict:
    weights = params_b * 1e9 * bits / 8 / 1e9
    kv = 2 * layers * kv_heads * head_dim * ctx * 2 / 1e9                 # K y V en fp16
    need = weights + kv + margin_gb
    mem = hw.get("vram_gb") or hw.get("unified_gb") or hw.get("ram_gb", 0)
    bw = hw.get("mem_bw_gbs")
    act = (active_params_b or params_b) * bits / 8
    return {"need_gb": round(need, 2), "fits": need <= mem, "available_gb": mem, "tok_s_est": round(bw / act, 1) if bw else None,
            "inputs": {"weights_gb": round(weights, 2), "kv_gb": round(kv, 2), "margin_gb": margin_gb, "bits": bits, "ctx": ctx},
            "verify": "medir tokens/s y TTFT reales: la medición sustituye a esta estimación"}


class Measured:
    def __init__(self): self.m = {}
    def record(self, model: str, tok_s: float, ttft_ms: float): self.m[model] = {"tok_s": tok_s, "ttft_ms": ttft_ms}
    def best(self, model: str, estimate: dict) -> dict: return {**estimate, **self.m[model], "source": "medido"} if model in self.m else {**estimate, "source": "estimado"}


# ── AND-253: perfiles modelo:perfil ────────────────────────────────────────────────────────────────────
RELOAD_KEYS = frozenset(("num_ctx", "num_gpu", "flash_attn"))


class Profiles:
    def __init__(self): self.p = {}
    def define(self, model: str, name: str, **opts): self.p[f"{model}:{name}"] = opts
    def resolve(self, alias: str) -> tuple[str, dict]:
        if alias not in self.p:
            return alias, {}
        return alias.rsplit(":", 1)[0], dict(self.p[alias])
    def needs_reload(self, a: str, b: str) -> bool:
        ma, oa = self.resolve(a); mb, ob = self.resolve(b)
        return ma != mb or any(oa.get(k) != ob.get(k) for k in RELOAD_KEYS)


# ── AND-260: disparadores ─────────────────────────────────────────────────────────────────────────────────
class Triggers:
    def __init__(self, token: str, allow: list[str], debounce_s: float = 1.0, clock=time.monotonic):
        self.token, self.allow, self.deb, self.clock, self.last, self.jobs = token, allow, debounce_s, clock, {}, []

    def file_changed(self, path: str) -> bool:
        if not any(fnmatch.fnmatch(path, a) for a in self.allow):
            return False
        t = self.clock()
        if path in self.last and t - self.last[path] < self.deb:
            self.last[path] = t; return False                          # espera: colapsa guardados repetidos
        self.last[path] = t
        self.jobs.append({"trigger": "file", "path": path, "payload_trusted": False, "approval": "required"})
        return True

    def webhook(self, auth: str | None, payload: dict) -> bool:
        if not auth or not hmac.compare_digest(auth.encode(), f"Bearer {self.token}".encode()):
            return False
        self.jobs.append({"trigger": "webhook", "payload": payload, "payload_trusted": False, "approval": "required"})
        return True


# ── AND-266: registro de comprobaciones en commit/PR ──────────────────────────────────────────────────────
def evidence_block(checks: list[dict]) -> str:
    lines = ["## Comprobaciones"]
    if not checks:
        lines.append("- SIN EVIDENCIA: no se ejecutó ninguna comprobación")
    for c in checks:
        lines.append(f"- [{c.get('level', 'E0')}] `{c.get('cmd', '')}` → {c.get('result', 'no ejecutado')}")
    lines.append("## No comprobado\n" + ("\n".join(f"- {x}" for x in checks and [c['not_checked'] for c in checks if c.get('not_checked')] or ["- (declarar)"])))
    return "\n".join(lines)


# ── AND-267: perfiles de sandbox composables (generación; sin aplicar) ───────────────────────────────────────
def sandbox_profile(cwd: str, *, home: str, extra_ro: list[str] = (), local_denies: list[str] = (), platform: str = "linux", available: bool = True) -> dict:
    if not available:
        raise RuntimeError("sin aislamiento disponible: falla cerrado")
    rules = [("deny", "*"), ("allow-meta", home), ("allow-rw", cwd), ("deny", f"{cwd}/.env"), ("deny", f"{cwd}/**/.env")]
    rules += [("allow-ro", p) for p in extra_ro]
    rules += [("deny", p) for p in local_denies]                         # el perfil local va AL FINAL: solo estrecha
    return {"platform": platform, "engine": "sandbox-exec" if platform == "darwin" else "bwrap/landlock", "rules": rules}


def sandbox_allows(profile: dict, op: str, path: str) -> bool:
    """Denegar por defecto; un `deny` (incluido el perfil local, que va al final) gana siempre sobre cualquier permiso."""
    def under(pat):
        return path == pat or fnmatch.fnmatch(path, pat) or path.startswith(pat.rstrip("/") + "/")
    allowed = False
    for kind, pat in profile["rules"]:
        if kind == "deny" and pat != "*" and under(pat):
            return False
        if kind == "allow-rw" and under(pat):
            allowed = True
        elif kind == "allow-ro" and under(pat):
            allowed = allowed or op in ("read", "stat")
        elif kind == "allow-meta" and path == pat and op == "stat":
            allowed = True
    return allowed


# ── AND-269: herramientas personalizadas con política propia ───────────────────────────────────────────────
class Guardian:
    def __init__(self, policy, ask, creds):
        self.policy, self.ask, self.creds, self.trace = policy, ask, creds, []

    def call(self, tool: str, args: dict, fn):
        v = self.policy(tool, args)
        if v == "ask" and not self.ask(tool, args):
            v = "deny"
        self.trace.append({"tool": tool, "args": args, "verdict": v})
        if v == "deny":
            raise PermissionError(f"{tool}: denegada por la política")
        return fn({**args, **self.creds(tool)})                           # las credenciales las añade el guardián, no el programa


class CustomTool:
    def __init__(self, name: str, program, allowed_args: set[str], owner: str):
        self.name, self.program, self.allowed, self.owner, self.shared = name, program, allowed_args, owner, False

    def publish(self, actor: str):
        if actor != self.owner:
            raise PermissionError("solo el propietario puede publicarla")
        self.shared = True

    def run(self, guardian: Guardian, **args):
        extra = set(args) - self.allowed
        if extra:
            raise PermissionError(f"argumentos fuera de la política de la herramienta: {sorted(extra)}")
        return self.program(guardian, **args)


# ── AND-272: CLI de MCP (lógica; la E/S la inyecta el comando) ────────────────────────────────────────────────
def mcp_cli(cmd: str, server, args: dict | None = None, *, tunnel_consent: bool = False) -> str:
    if cmd == "tunnel":
        if not tunnel_consent:
            return json.dumps({"ok": False, "error": "túnel sin consentimiento"}, sort_keys=True)
        return json.dumps({"ok": True, "tunnel": "pendiente"}, sort_keys=True)
    if cmd == "list":
        return json.dumps({"ok": True, "tools": sorted(t["name"] for t in server.list_tools())}, sort_keys=True)
    if cmd == "call":
        a = args or {}
        tool = next((t for t in server.list_tools() if t["name"] == a.get("name")), None)
        if tool is None:
            return json.dumps({"ok": False, "error": "herramienta inexistente"}, sort_keys=True)
        req = (tool.get("inputSchema") or {}).get("required", [])
        miss = [r for r in req if r not in a.get("params", {})]
        if miss:
            return json.dumps({"ok": False, "error": f"faltan parámetros: {miss}"}, sort_keys=True)
        return json.dumps({"ok": True, "result": server.call(a["name"], a.get("params", {}))}, sort_keys=True, ensure_ascii=False)
    return json.dumps({"ok": False, "error": "comando desconocido"}, sort_keys=True)


# ── AND-210: relleno de credenciales (el valor nunca vuelve al modelo) ──────────────────────────────────────────
class CredentialFill:
    def __init__(self, vault: dict[str, dict]): self.vault, self.used = vault, set()
    def accounts_for(self, domain: str) -> int:                          # el modelo solo ve cuántas hay
        return len(self.vault.get(domain, {}))
    def fill(self, page_domain: str, account: str, confirm, setter, *, once: bool = False) -> dict:
        if account not in self.vault.get(page_domain, {}):             # coincidencia EXACTA de dominio
            return {"filled": False, "why": "sin cuenta para ese dominio"}
        if once and (page_domain, account) in self.used:
            return {"filled": False, "why": "uso único ya consumido"}
        if not confirm(page_domain, account):
            return {"filled": False, "why": "sin confirmación"}
        setter(self.vault[page_domain][account]); self.used.add((page_domain, account))
        return {"filled": True}                                         # sin devolver el valor


# ── AND-268: espacios efímeros (almacén por contenido en memoria; worktrees reales = pendiente) ───────────────────
class CasStore:
    def __init__(self): self.blobs, self.commits = {}, []
    def commit(self, tree: dict[str, str], parent: int | None = None) -> int:
        for t in tree.values():
            self.blobs.setdefault(hashlib.sha256(t.encode()).hexdigest(), t)
        self.commits.append({"tree": {p: hashlib.sha256(t.encode()).hexdigest() for p, t in tree.items()}, "parent": parent}); return len(self.commits) - 1
    def checkout(self, cid: int) -> dict[str, str]: return {p: self.blobs[h] for p, h in self.commits[cid]["tree"].items()}
    def merge(self, base: int, a: int, b: int, last_wins: set[str] = frozenset()) -> dict:
        ta, tb, t0 = self.commits[a]["tree"], self.commits[b]["tree"], self.commits[base]["tree"]
        out, conflicts = {}, []
        for p in set(ta) | set(tb) | set(t0):
            va, vb, v0 = ta.get(p), tb.get(p), t0.get(p)
            if va == vb: res = va
            elif va == v0: res = vb
            elif vb == v0: res = va
            elif p in last_wins: res = vb
            else: conflicts.append(p); continue
            if res is not None: out[p] = res
        if conflicts:
            raise ValueError(f"conflicto: {sorted(conflicts)}")
        return {p: self.blobs[h] for p, h in out.items()}
