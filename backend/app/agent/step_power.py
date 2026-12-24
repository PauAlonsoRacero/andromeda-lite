"""One bounded hand-off, preserving tool history and the current permission scope."""
import asyncio
import math
import json
from urllib.parse import urlparse


def fits(b, ctx, available, device):
    weight = b.get('peso_gib')
    kv = getattr(b.get('kv'), 'bytes_per_token', None)
    if not all(isinstance(v, (float, int)) and math.isfinite(v) and v > 0
               for v in (weight, kv, ctx, available, b.get('max_ctx'))):
        return False
    need = weight + kv * ctx / 2**30
    return (ctx <= b['max_ctx'] and need * 1.15 + 1.5 <= available
            and (not device or (need * 1.15 <= device and (b.get('cabe_ctx') or 0) >= ctx)))


async def promote(loop, request, base, data_dir, capabilities, make_chat, messages):
    from app.agent.model_handoff import FallbackChat, is_cloud
    from app.context.kv_budget import model_budget
    from app.providers import capable_model as cm
    from app.providers import model_class
    from app.models.catalog import CATALOG
    from app.providers import single_model
    import psutil

    old = loop.model
    if not old or is_cloud(old) or urlparse(base).hostname not in ('127.0.0.1','localhost','::1'):
        return False
    state = request.app.state
    catalog = {m['name'].lower():m for m in CATALOG}
    size = cm._params(old,catalog)
    if not size or loop.mode != 'act' or single_model.generation_busy(base,old):
        return False
    device = float(getattr(getattr(state,'hardware',None),'total_vram_gb',0) or 0)
    vision = any(m.get('images') or isinstance(m.get('content'),list) for m in messages)
    candidates = cm.candidatos(old,list(state.registry.available_models),datos=model_class._load(data_dir/'model_profiles.json'),
                               catalogo=catalog,necesita_vision=vision)
    larger = [c['model'] for c in candidates if (cm._params(c['model'],catalog) or 0)>size and not is_cloud(c['model'])]
    for target in larger[:3]:
        b = await model_budget(base,target,device or None)
        if not fits(b,loop.num_ctx,psutil.virtual_memory().available/2**30,device):
            continue
        caps = await capabilities(base,target)
        if loop.tool_mode=='native' and not caps.tools:
            continue
        if loop.cancel.is_set() or loop._limit_reached() or single_model.generation_busy(base,old):
            return False
        new = make_chat(base,target,options={'num_ctx':loop.num_ctx})
        def revert(exc):
            loop.model=old
            state.model_switch={'from_model':target,'to_model':old,'reason':'fallback'}
            loop._emit(type='model_handoff_reverted',from_model=target,to_model=old,error=type(exc).__name__)
        await single_model.activate(base,target)
        loop._chat_raw=FallbackChat(new,loop._chat_raw,revert)
        loop.promoted_model=target
        loop.model=target
        state.model_switch={'from_model':old,'to_model':target,'reason':'rounds'}
        loop._emit(type='escalation_auto',**state.model_switch)
        return True
    return False


async def try_promote(loop, *args):
    try:
        return await asyncio.wait_for(promote(loop,*args),timeout=7)
    except Exception as exc:
        loop._emit(type='power_skipped',reason=type(exc).__name__)
        return False


def observed_profiles(profiles, model, spans):
    """Use provider-reported generation times, excluding queue, loading, tools and prefill."""
    import statistics
    samples = []
    for span in spans[-24:]:
        if span.get("kind") != "llm" or not span.get("ok") or span.get("name") != model:
            continue
        tokens, ns = span.get("tokens_out"), span.get("eval_ns")
        if isinstance(tokens, int) and tokens >= 48 and isinstance(ns, int) and ns > 0:
            samples.append(tokens * 1e9 / ns)
    if len(samples) < 2:
        return profiles
    rate = statistics.median(samples)
    if not 0 < rate < 10000:
        return profiles
    updated = {**profiles.get(model, {}), "fuente": "turno local", "coste": {"live": {"generacion_tok_s": rate}}}
    return {model: updated, **{k: v for k, v in profiles.items() if k != model}}


def alternatives(current, installed, profiles, mode):
    """Filter before any hardware probes. Size alone does not predict speed."""
    from app.agent import model_handoff as mh
    from app.providers.capable_model import _params
    from app.models.catalog import CATALOG
    catalog = {m["name"].lower(): m for m in CATALOG}
    size = _params(current, catalog)
    speed = mh.gen_tps(profiles, current)[0]
    if not size or not speed or not math.isfinite(speed) or mh.is_cloud(current):
        return []
    valid = []
    for name in sorted(set(installed)):
        if mh.is_cloud(name) or not 0 < (_params(name, catalog) or 0) < size:
            continue
        rate = mh.gen_tps(profiles, name)[0]
        if rate and math.isfinite(rate) and rate > speed and mh.quality_ok(profiles, name, mode)[0]:
            valid.append(name)
    return valid


async def downshift(loop, request, base, capabilities, make_chat, messages, rnd):
    """Once per plan, at a completed step. Never replay calls or reset budgets."""
    from app.agent import model_handoff as mh
    from app.context.kv_budget import model_budget
    from app.providers import single_model
    import psutil

    state = request.app.state
    old = loop.model
    if (loop.mode != "act" or rnd < 2 or loop.max_rounds-rnd < mh.MIN_REMAINING_ROUNDS
            or urlparse(base).hostname not in ("127.0.0.1", "localhost", "::1")
            or any(m.get("images") or isinstance(m.get("content"), list) for m in messages)
            or getattr(loop.mailbox, "applied", None) or single_model.generation_busy(base, old)):
        return
    if any(s.get("ok") is False for s in loop.spans[-3:]):
        return
    if not getattr(loop, "plan_store", None):
        return
    if not hasattr(loop, "_power_profiles"):
        loop._power_profiles = mh.load_profiles()
    profiles = observed_profiles(loop._power_profiles, old, loop.spans)
    candidates = alternatives(old, state.registry.available_models, profiles, loop.tool_mode)
    if not candidates:
        return
    def switched(ev):
        state.model_switch = {"from_model": old, "to_model": ev["to_model"], "reason": "handoff"}

    ctl = mh.HandoffController(capaz=old, eficiente="", auto=True, profiles=profiles, base=base,
                               activate=single_model.activate, on_switch=switched,
                               make_chat=lambda name: make_chat(base, name, options={"num_ctx": loop.num_ctx}))
    inp = ctl._inputs(loop, messages, rnd)
    if not inp or not any(isinstance(i, dict) and i.get("status") in ("completed", "done") for i in inp["plan"]):
        return
    loop.step_down = None
    inp["remaining"] -= 1  # final response does not use tools
    inp["ctx"] += loop.meter.estimate(json.dumps(loop._schemas()), model=old)
    if inp["ctx"] > .8 * loop.num_ctx:
        return
    offers = []
    for name in candidates:
        ctl.eficiente = name
        est = ctl._estimate(loop, inp)
        if est["compensa"]:
            offers.append((est["ahorro_s"] - est["coste_s"]["total"], name, est))
    device = float(getattr(getattr(state, "hardware", None), "total_vram_gb", 0) or 0)
    for _, name, est in sorted(offers, reverse=True)[:3]:
        budget = await model_budget(base, name, device or None)
        if not fits(budget, loop.num_ctx, psutil.virtual_memory().available/2**30, device):
            continue
        if loop.tool_mode == "native" and not (await capabilities(base, name)).tools:
            continue
        if (loop.cancel.is_set() or loop._limit_reached() or single_model.generation_busy(base, old)
                or (loop.mailbox and loop.mailbox.pending())):
            return
        ctl.eficiente = name
        await ctl._switch(loop, messages, inp, est, auto=True)
        return
    loop._log("state_change", state="handoff_skipped", reason="sin_ventaja_viable")


async def try_downshift(loop, *args):
    try:
        await asyncio.wait_for(downshift(loop, *args), timeout=3)
    except Exception as exc:
        loop.step_down = None
        loop._emit(type="power_skipped", reason=type(exc).__name__)
