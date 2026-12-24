"""model_class.py — CLASE de un modelo en Andromeda (lote BANCO-RAPIDO-CLASES, petición de Pau del 25-nov).

Tres clases, con origen y fecha, a partir de lo MEDIDO (nunca del nombre). Reutiliza `core/tool_profile.py` (etiqueta medida) y las
fichas por modelo (`model_profiles.json`: sonda de fiabilidad + `harness` del banco multimodelo):

  · «adaptado»   Adaptado a Andromeda: el banco (o la sonda) lo verificó por encima del umbral y su perfil está aplicado
                 (modo de herramientas, límites…). Funciona normal.
  · «compatible» Compatible sin adaptar: puede usar herramientas (Ollama declara «tools», o structured es viable) pero no está
                 verificado en este equipo o quedó por debajo del umbral. Funciona con un aviso discreto y «Verificar ahora».
  · «solo_chat»  Solo chat: MEDIDO que no puede usar herramientas (cribado fallido en todos los modos o ningún modo viable). El
                 agente, Code y las herramientas se desactivan para ese modelo (el bucle no recibe herramientas) y se sugieren
                 modelos adaptados.

REGLA (explícita; umbrales configurables con ANDROMEDA_CLASE_UMBRAL_TOOLS / _CODE / _IC_INF):
  1. Registro del banco/verificación (`harness.clase`) VIGENTE → manda. Caduca si cambió el digest del modelo en Ollama (nuevo pull)
     o la versión del harness (`HARNESS_VERSION`); caducado se ignora y se reclasifica como sin medir (con `expired` = motivo).
  2. Sin registro vigente, lo medido antes de este lote (tool_profile): verificado → adaptado; «ningún modo sirve» → solo_chat.
  3. Sin medición: compatible (declare o no «tools»: structured se intenta, sin verificar). DECISIÓN: «sin modo estructurado viable
     medido» se interpreta como «medido como NO viable»; un modelo sin «tools» y sin medir NO se bloquea (hoy funciona en structured).
Medida → clase (`clase_desde_medida`): ningún modo pasa el cribado → solo_chat; algún modo con tools ≥ umbral_tools y el mejor modo de
Code ≥ umbral_code (estimación puntual; opcionalmente el límite inferior del IC95 de Wilson ≥ ANDROMEDA_CLASE_UMBRAL_IC_INF) →
adaptado; si no → compatible. Native solo si Ollama declara «tools».
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

from app.platform_support import paths as _paths

CLASES = ("adaptado", "compatible", "solo_chat")
# Versión del harness: sube cuando cambia algo que invalida lo medido (bucle, parser, reparación, banco). La usa también la caché del
# banco (`eval/harness_perfiles.clave_cache`). r3 = lote BANCO-RAPIDO-CLASES.
HARNESS_VERSION = "1.2-r3"
UMBRALES = {"tools": 0.85, "code": 0.70, "ic_inf": None}
_ENV = {"tools": "ANDROMEDA_CLASE_UMBRAL_TOOLS", "code": "ANDROMEDA_CLASE_UMBRAL_CODE", "ic_inf": "ANDROMEDA_CLASE_UMBRAL_IC_INF"}


def umbrales(extra: dict | None = None) -> dict:
    out = dict(UMBRALES)
    for k, env in _ENV.items():
        v = os.environ.get(env, "").strip()
        if v:
            try:
                f = float(v)
                if 0.0 <= f <= 1.0:
                    out[k] = f
            except ValueError:
                pass
    out.update({k: v for k, v in (extra or {}).items() if k in out and v is not None})
    return out


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    """Intervalo de confianza de Wilson (95 % por defecto) de una proporción k/n."""
    if not n:
        return None, None
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(max(0.0, centro - m), 4), round(min(1.0, centro + m), 4)


def _store_path() -> Path:
    return _paths.data_dir() / "model_profiles.json"


def _load(path: Path | None = None) -> dict:
    from app.providers import tool_profile
    return tool_profile._load(path or _store_path())


def _prop(par) -> dict | None:
    if not isinstance(par, (list, tuple)) or len(par) != 2 or not par[1]:
        return None
    k, n = int(par[0]), int(par[1])
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "p": round(k / n, 4), "ic95": [lo, hi]}


def clase_desde_medida(medidas: dict, *, declared_tools: bool | None, umbral: dict | None = None) -> dict:
    """`medidas`: {modo: {"cribado": bool|None, "tools": [k, n], "code": [k, n]}} → {clase, modo, modo_code, motivo, medidas, umbrales}."""
    U = umbrales(umbral)
    det: dict = {}
    viables = []
    for md, m in (medidas or {}).items():
        if md == "native" and declared_tools is False:
            continue                                   # nunca herramientas nativas a quien no declara «tools»
        t, c = _prop(m.get("tools")), _prop(m.get("code"))
        det[md] = {"cribado": m.get("cribado"), "tools": t, "code": c}
        if m.get("cribado") is False:
            continue
        if m.get("cribado") is None and (t is None or t["p"] < 0.5):
            continue
        viables.append(md)
    base = {"umbrales": U, "medidas": det}
    if not viables:
        modos = " y ".join(sorted((medidas or {}).keys())) or "ningún modo"
        return {**base, "clase": "solo_chat", "modo": None, "modo_code": None,
                "motivo": f"cribado fallido en {modos}: el modelo no usa herramientas de forma fiable"}

    def pasa(x, u):
        return bool(x and x["p"] >= u and (U["ic_inf"] is None or (x["ic95"][0] or 0) >= U["ic_inf"]))
    best_t = max(viables, key=lambda md: ((det[md]["tools"] or {}).get("p", -1), md == "native"))
    con_code = [md for md in viables if det[md]["code"]]
    best_c = max(con_code, key=lambda md: (det[md]["code"]["p"], md == best_t)) if con_code else None
    ok_t = [md for md in viables if pasa(det[md]["tools"], U["tools"])]
    ok_c = pasa(det[best_c]["code"], U["code"]) if best_c else False
    if ok_t and ok_c:
        modo = max(ok_t, key=lambda md: (det[md]["tools"]["p"], md == "native"))
        return {**base, "clase": "adaptado", "modo": modo, "modo_code": best_c,
                "motivo": f"tools {det[modo]['tools']['p']:.0%} ({modo}) y code {det[best_c]['code']['p']:.0%} ({best_c}) ≥ umbral"}
    falta = []
    if not ok_t:
        x = det[best_t]["tools"]
        falta.append(f"tools {x['p']:.0%} < umbral {U['tools']:.0%}" if x else "tools sin medir")
    if not ok_c:
        x = det[best_c]["code"] if best_c else None
        falta.append(f"code {x['p']:.0%} < umbral {U['code']:.0%}" if x else "code sin medir")
    return {**base, "clase": "compatible", "modo": best_t, "modo_code": best_c, "motivo": "por debajo del umbral o sin medir: " + "; ".join(falta)}


def _caducada(reg: dict, digest: str | None, harness_version: str) -> str | None:
    if reg.get("harness_version") != harness_version:
        return "harness"
    if digest and reg.get("digest") and digest != reg.get("digest"):
        return "digest"
    return None


def classify(model: str, caps=None, *, data: dict | None = None, path: Path | None = None, digest: str | None = None,
             harness_version: str = HARNESS_VERSION) -> dict:
    """Clase del modelo + etiqueta «nativo Andromeda» y rendimiento medido (`harness.auditoria`, ver `registrar_auditoria`)."""
    datos = data if data is not None else _load(path)
    out = _clase_base(model, caps, data=datos, digest=digest, harness_version=harness_version)
    aud = auditoria_de(model, datos, digest, harness_version)
    out["nativo"] = bool(aud and aud.get("nativo") and not aud.get("expired") and out.get("class") != "solo_chat")
    out["rendimiento"] = aud.get("rendimiento") if aud else None
    out["auditoria"] = ({k: aud.get(k) for k in ("fecha", "perfil", "razones", "expired", "hardware")} if aud else None)
    return out


def auditoria_de(model: str, data: dict, digest: str | None = None, harness_version: str = HARNESS_VERSION) -> dict | None:
    """Registro de la auditoría de agente real del modelo, con `expired` («digest» si cambió el modelo, «harness» si cambió la versión)."""
    h = ((data.get(model) or {}).get("harness") or {}) if isinstance(data.get(model), dict) else {}
    reg = h.get("auditoria")
    if not isinstance(reg, dict):
        return None
    return {**reg, "expired": _caducada(reg, digest, harness_version)}


def registrar_auditoria(path: Path | None, model: str, rec: dict) -> dict:
    """Guarda `harness.auditoria` = {nativo, razones, rendimiento{…latencia, tok/s, tokens…}, perfil, fecha, digest, harness_version, hardware}.
    «Nativo Andromeda» = pasó la auditoría de agente real (tareas por /api/agent/jobs con comprobaciones deterministas) en ESTE equipo;
    caduca con el digest del modelo y con la versión del harness, igual que la clase. Escritura atómica; no toca nada más de la ficha."""
    from app.platform_support.fsutil import atomic_write_text
    p = Path(path or _store_path())
    datos = _load(p)
    h = datos.setdefault(model, {}).setdefault("harness", {})
    reg = {k: v for k, v in rec.items() if k in ("nativo", "razones", "rendimiento", "perfil", "fecha", "digest", "harness_version", "hardware", "criterios")}
    reg.setdefault("fecha", time.strftime("%Y-%m-%dT%H:%M:%S"))
    reg.setdefault("harness_version", HARNESS_VERSION)
    h["auditoria"] = reg
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(datos, ensure_ascii=False, indent=1))
    return reg


def _clase_base(model: str, caps=None, *, data: dict | None = None, path: Path | None = None, digest: str | None = None,
                harness_version: str = HARNESS_VERSION) -> dict:
    """Clase del modelo para la API y el bucle. `caps`: ModelCaps o lista de capacidades de /api/show (None = desconocido);
    `digest`: el de /api/tags ahora (None = no se sabe: no se invalida por digest)."""
    from app.providers import tool_profile
    datos = data if data is not None else _load(path)
    tp = tool_profile.resolve(model, caps, data=datos)
    h = ((datos.get(model) or {}).get("harness") or {}) if isinstance(datos.get(model), dict) else {}
    reg = h.get("clase") if isinstance(h.get("clase"), dict) else None
    expired = None
    out = {"model": model, "declared_tools": tp["declared_tools"], "mode": tp["mode"], "tools_status": tp["status"]}
    if reg and reg.get("clase") in CLASES:
        expired = _caducada(reg, digest, harness_version)
        if expired is None:
            src = "probe" if str(reg.get("origen") or "").startswith("sonda") else "bench"
            return {**out, "class": reg["clase"], "source": src, "origin": reg.get("origen"), "date": reg.get("fecha"),
                    "reason": reg.get("motivo") or "", "expired": None, "mode": reg.get("modo") or tp["mode"],
                    "measures": reg.get("medidas"), "verify": reg["clase"] != "adaptado"}
    if expired is None and tp["status"] in ("native_verified", "structured_verified"):
        return {**out, "class": "adaptado", "source": tp["source"] if tp["source"] in ("bench", "probe") else "bench",
                "origin": tp["source"], "date": tp["measured_at"], "reason": tp["reason"], "expired": None, "verify": False}
    if expired is None and tp["status"] == "none":
        return {**out, "class": "solo_chat", "source": "bench" if any(o.get("k") == "bench" for o in tp["origin"]) else "probe",
                "origin": "medido", "date": tp["measured_at"], "reason": "medido: ningún modo de herramientas sirve", "expired": None,
                "verify": True}
    src = "declared" if tp["declared_tools"] is not None else "unknown"
    motivo = ("Ollama declara «tools»: sin verificar en este equipo" if tp["declared_tools"]
              else "sin «tools» declarado: se usa JSON estructurado sin verificar" if tp["declared_tools"] is False
              else "sin capacidades declaradas ni medición")
    if expired:
        motivo = ("la clasificación caducó (" + ("el modelo cambió en Ollama" if expired == "digest" else "cambió la versión del harness")
                  + "): " + motivo)
    return {**out, "class": "compatible", "source": src, "origin": src, "date": None, "reason": motivo, "expired": expired, "verify": True}


def sugerencias(data: dict, instalados: list[str] | None = None, *, excluir: str | None = None, maximo: int = 3) -> list[str]:
    """Modelos ADAPTADOS (registro vigente por versión de harness) entre los instalados, para sugerir cuando uno es «solo chat»."""
    out = []
    for m in (instalados if instalados is not None else list(data)):
        if m == excluir or not isinstance(data.get(m), dict):
            continue
        try:
            if classify(m, None, data=data)["class"] == "adaptado":
                out.append(m)
        except Exception:                                  # noqa: BLE001
            continue
    return out[:maximo]


def registrar(path: Path | None, model: str, clase: dict) -> dict:
    """Guarda la clase medida en la ficha del modelo (`harness.clase`, escritura atómica) y APLICA el perfil mínimo: si el banco no
    tiene ya un `tool_mode` aplicado a mano, escribe el modo verificado (`harness.ajustes.tool_mode[_code]` con `de_clase`)."""
    from app.platform_support.fsutil import atomic_write_text
    p = Path(path or _store_path())
    datos = _load(p)
    ficha = datos.setdefault(model, {})
    if not isinstance(ficha.get("harness"), dict):
        ficha["harness"] = {}
    h = ficha["harness"]
    reg = {k: v for k, v in clase.items() if k in ("clase", "fecha", "origen", "digest", "harness_version", "modo", "modo_code",
                                                    "motivo", "medidas", "umbrales", "perfil")}
    reg.setdefault("fecha", time.strftime("%Y-%m-%dT%H:%M:%S"))
    reg.setdefault("harness_version", HARNESS_VERSION)
    h["clase"] = reg
    aj = h.setdefault("ajustes", {})
    for clave, modo in (("tool_mode", reg.get("modo")), ("tool_mode_code", reg.get("modo_code"))):
        previo = aj.get(clave)
        if isinstance(previo, dict) and not previo.get("de_clase"):
            continue                                       # ajuste del banco completo aplicado a mano: no se pisa
        if modo in ("native", "structured") and reg["clase"] == "adaptado":
            aj[clave] = {"valor": modo, "motivo": f"verificación {reg.get('perfil') or ''}: {reg.get('motivo') or ''}".strip(), "de_clase": True}
        else:                                              # ya no está adaptado: fuera el modo que puso una verificación anterior
            aj.pop(clave, None)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(datos, ensure_ascii=False, indent=1))
    return reg


# ── razonamiento («think») por tipo de tarea (lote EVALUAR-MODOS) ────────────────────────────────────────────────────
# `python -m eval.evaluar --modo completo` mide con y sin razonamiento en un subconjunto y recomienda por tipo de tarea; con
# `--aplicar-think` la recomendación se guarda en `harness.think` (con evidencia y revisable a mano). La app solo la usa si nadie fijó
# el nivel (petición `think_level` o ANDROMEDA_AGENT_THINK_LEVEL): «activar» → razona, «apagar» → no. Caduca con el digest.
TAREAS_THINK = ("instrucciones", "matematicas", "conocimiento", "herramientas", "codigo")
_THINK_CACHE: dict = {}


def registrar_think(path: Path | None, model: str, rec: dict) -> dict:
    """Guarda la recomendación de razonamiento del modelo (`harness.think`, escritura atómica). `rec`: {"por_tarea": {tarea:
    {"decision": "activar"|"apagar"|"sin_evidencia", ...}}, "digest", "fecha", "fuente"}."""
    from app.platform_support.fsutil import atomic_write_text
    p = Path(path or _store_path())
    datos = _load(p)
    ficha = datos.setdefault(model, {})
    if not isinstance(ficha.get("harness"), dict):
        ficha["harness"] = {}
    reg = {"por_tarea": {t: v for t, v in (rec.get("por_tarea") or {}).items() if t in TAREAS_THINK and isinstance(v, dict)},
           "digest": rec.get("digest"), "fecha": rec.get("fecha") or time.strftime("%Y-%m-%dT%H:%M:%S"),
           "fuente": rec.get("fuente") or "eval.evaluar", "revisable": True}
    ficha["harness"]["think"] = reg
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(datos, ensure_ascii=False, indent=1))
    _THINK_CACHE.clear()
    return reg


def think_nivel(model: str | None, tarea: str, *, data: dict | None = None, path: Path | None = None) -> str | None:
    """Nivel de razonamiento aplicado al perfil para (modelo, tarea): "high" (activar), "low" (apagar) o None (sin recomendación).
    Lee `model_profiles.json` con caché por fecha de modificación (barato en cada petición)."""
    if not model or tarea not in TAREAS_THINK:
        return None
    if data is None:
        p = Path(path or _store_path())
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            return None
        hit = _THINK_CACHE.get(str(p))
        if not hit or hit[0] != mt:
            hit = (mt, _load(p))
            _THINK_CACHE[str(p)] = hit
        data = hit[1]
    ficha = data.get(model) if isinstance(data.get(model), dict) else None
    reg = ((ficha or {}).get("harness") or {}).get("think") if ficha else None
    d = ((reg or {}).get("por_tarea") or {}).get(tarea) if isinstance(reg, dict) else None
    dec = d.get("decision") if isinstance(d, dict) else None
    return {"activar": "high", "apagar": "low"}.get(dec)


# ── digest actual en Ollama (caché corta: la clase caduca si cambia) ────────────────────────────────────────────────────
_DIGESTS: dict[str, tuple[float, dict]] = {}
_DIGEST_TTL = 30.0


async def digests(base: str, timeout: float = 2.0) -> dict:
    hit = _DIGESTS.get(base)
    if hit and time.monotonic() - hit[0] < _DIGEST_TTL:
        return hit[1]
    try:
        import httpx
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as c:
            r = await c.get(f"{base.rstrip('/')}/api/tags")
            d = {m.get("name"): m.get("digest") for m in (r.json().get("models") or []) if m.get("name")}
    except Exception:                                      # noqa: BLE001 — sin Ollama no se invalida nada por digest
        d = {}                                             # (también se recuerda un rato: no repetir la espera en cada trabajo)
    _DIGESTS[base] = (time.monotonic(), d)
    return d


async def digest_of(base: str, model: str) -> str | None:
    d = await digests(base)
    return d.get(model) or d.get(model + ":latest") or (d.get(model[:-7]) if model.endswith(":latest") else None)


# ── «Verificar ahora»: perfil rápido en segundo plano, en ESTE proceso (respeta el cerrojo de un solo LLM) ────────────────
PERFILES_VERIFICACION = ("rapido",)


async def _verificar_runner(base: str, model: str, *, perfil: str, log=None) -> dict:
    """Banco rápido (code + tools) si `eval/` está disponible (repo); si no (app empaquetada), la sonda de fiabilidad existente."""
    try:
        from eval import harness_multi as hm
    except Exception:                                      # noqa: BLE001
        hm = None
    if hm is not None:
        return await hm.verificar_modelo(base, model, perfil=perfil, log=log or (lambda *_: None))
    from app.providers.tool_capabilities import model_capabilities
    from app.providers.tool_reliability import assess
    from app.agent.ollama_chat import make_chat
    caps = await model_capabilities(base, model)
    perfil_sonda = await assess(make_chat(base, model, options={"temperature": 0, "num_ctx": 4096}, timeout=120.0), model,
                                declared_tools=caps.tools, declared_vision=bool(getattr(caps, "vision", False)))
    rating = perfil_sonda.get("tools_rating")
    clase = "adaptado" if rating == "fiable" else ("solo_chat" if rating == "no" else "compatible")
    return {"clase": clase, "origen": "sonda", "modo": perfil_sonda.get("recommended_mode"), "digest": await digest_of(base, model),
            "harness_version": HARNESS_VERSION, "perfil": "sonda", "motivo": f"sonda de fiabilidad: {rating}", "_sonda": perfil_sonda}


async def verificar(base: str, model: str, *, perfil: str = "rapido", path: Path | None = None) -> dict:
    reg = await _verificar_runner(base, model, perfil=perfil)
    sonda = reg.pop("_sonda", None)
    if sonda is not None:
        from app.providers.tool_reliability import ProfileStore
        ProfileStore(Path(path or _store_path())).put(sonda)
    return registrar(path, model, reg)
