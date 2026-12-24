"""skills/llm_profiles.py — NEW-110: perfil MEDIDO por modelo para las skills de config/skills/llm/.

Las skills de uso de LLM llevan el procedimiento; las cifras por modelo viven aparte, en `config/skills/llm/perfiles-modelos.json`,
GENERADO por `scripts/skills_catalog.py` a partir de `eval/results/telemetria-*.json` (banco multimodelo, NEW-88/99). Reglas:
  · Solo lo medido. Lo que el banco no midió sale como «no medido» (p. ej. el contexto EFECTIVO: el nominal se muestra rotulado como
    declarado, nunca como capacidad).
  · Sin datos de usuario ni del equipo concreto (ni hw_id, ni rutas, ni procesos): modelo, digest, clase, cifras, equipo de medición
    (chip/RAM) y fecha.
  · En tiempo de ejecución se añade, si existe, la sonda LOCAL del registro de modelos (`model_profiles.json`, capabilities.summary),
    rotulada como «medido en este equipo»; nunca se escribe en la skill.
Cambiar de modelo cambia el perfil: `SkillRegistry.body_for(sk, model=…)` lo añade al cuerpo de las skills que declaran
`metadata.andromeda-model-profile: "true"`.
"""
from __future__ import annotations

import json
from pathlib import Path

NO_MEDIDO = "no medido"
PROFILES_FILE = "perfiles-modelos.json"
_cache: dict = {}


def _norm(model: str) -> str:
    m = str(model or "").strip().lower()
    return m[:-7] if m.endswith(":latest") else m


def _par(med: dict | None) -> dict | None:
    if not isinstance(med, dict) or not med.get("n"):
        return None
    return {"k": int(med.get("k") or 0), "n": int(med["n"]), "p": med.get("p")}


def build_from_results(results_dir: Path | str) -> dict:
    """Perfiles por modelo desde la telemetría del banco. El más reciente por modelo manda (fecha de la clase o del archivo)."""
    out: dict[str, dict] = {}
    for f in sorted(Path(results_dir).glob("telemetria-*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        eq = d.get("equipo") or {}
        equipo = {"chip": eq.get("chip") or eq.get("cpu"), "ram_gb": eq.get("ram_gb"), "so": eq.get("os")}
        fecha_arch = (d.get("fechas") or [None, None])[-1] or d.get("generado")
        for nombre, m in (d.get("modelos") or {}).items():
            if not isinstance(m, dict) or m.get("estado") != "medido":
                continue
            cl = m.get("clase") or {}
            fecha = cl.get("fecha") or fecha_arch
            previo = out.get(_norm(nombre))
            if previo and str(previo.get("fecha") or "") >= str(fecha or ""):
                continue
            herramientas = {}
            for modo, med in (cl.get("medidas") or {}).items():
                herramientas[modo] = {"cribado": med.get("cribado"), "tools": _par(med.get("tools")), "code": _par(med.get("code"))}
            coste = {}
            for suite, filas in (d.get("ranking") or {}).items():
                fila = next((r for r in filas or [] if r.get("modelo") == nombre), None)
                if fila:
                    coste[suite] = {k: fila.get(k) for k in ("config", "n", "exito", "generacion_tok_s", "latencia_p50_s",
                                                             "energia_j_media_tarea")}
            fallos = []
            for tool, r in ((d.get("herramientas_por_modelo") or {}).get(nombre) or {}).items():
                for tipo, cnt in (r.get("fallos") or {}).items():
                    fallos.append(f"{tool}: {tipo} ×{cnt} de {r.get('n')}")
            fallos += [a for a in d.get("avisos") or [] if isinstance(a, str) and f" {nombre}" in a][:6]
            ficha = m.get("ficha") or {}
            out[_norm(nombre)] = {
                "modelo": nombre, "digest": m.get("digest"), "fecha": fecha, "fuente": f"eval/results/{f.name}",
                "equipo": equipo, "parametros": ficha.get("parametros"), "cuantizacion": ficha.get("cuantizacion"),
                "clase": cl.get("clase"), "motivo_clase": cl.get("motivo"),
                "formato_herramientas": cl.get("modo") or NO_MEDIDO, "formato_code": cl.get("modo_code") or NO_MEDIDO,
                "herramientas": herramientas, "coste": coste, "fallos_conocidos": fallos,
                "contexto_efectivo": NO_MEDIDO, "contexto_nominal_declarado": ficha.get("contexto_max"),
            }
    return {"version": 1, "nota": "Generado por scripts/skills_catalog.py desde eval/results; solo cifras medidas.",
            "modelos": dict(sorted(out.items()))}


def load(base: Path | str) -> dict:
    p = Path(base) / "llm" / PROFILES_FILE
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        return {}
    if _cache.get("path") != str(p) or _cache.get("mt") != mt:
        try:
            _cache.update(path=str(p), mt=mt, data=json.loads(p.read_text(encoding="utf-8")).get("modelos") or {})
        except (OSError, ValueError):
            _cache.update(path=str(p), mt=mt, data={})
    return _cache["data"]


def _local(model: str) -> dict | None:
    try:
        from app.core import capabilities
        s = capabilities.summary(model)
    except Exception:                                         # noqa: BLE001 — el registro local es opcional
        return None
    return s if s.get("source") == "medido" else None


def profile_for(model: str, *, base: Path | str, local: bool = True) -> dict:
    p = dict(load(base).get(_norm(model)) or {})
    if not p:
        p = {"modelo": model, "estado": NO_MEDIDO}
    if local and (loc := _local(model)):
        p["sonda_local"] = {k: loc.get(k) for k in ("tools_rating", "json_ok", "recommended_mode", "tested_at")}
    return p


def _pct(par: dict | None) -> str:
    if not par:
        return NO_MEDIDO
    return f"{round(100 * par['k'] / par['n'])} % ({par['k']}/{par['n']})"


def render(p: dict) -> str:
    """Bloque breve (≈ 150–300 tokens) que se añade al cuerpo de la skill. Nunca inventa: cada hueco es «no medido»."""
    m = p.get("modelo") or "?"
    if p.get("estado") == NO_MEDIDO and "sonda_local" not in p:
        return (f"## Perfil del modelo activo: {m}\nNo medido en el banco de Andromeda: no afirmes capacidades (contexto efectivo, "
                "herramientas, coste). Usa los valores prudentes del procedimiento y sugiere «Verificar ahora» en Ajustes → Modelos.")
    L = [f"## Perfil del modelo activo: {m}"]
    if p.get("fecha"):
        eq = p.get("equipo") or {}
        L.append(f"Medido el {str(p['fecha'])[:10]} en {eq.get('chip') or 'equipo de medición'} ({p.get('fuente')}). "
                 "Otras máquinas: no extrapolar.")
        L.append(f"- Clase: {p.get('clase') or NO_MEDIDO}. Formato de herramientas medido: {p.get('formato_herramientas')}; "
                 f"para código: {p.get('formato_code')}.")
        for modo, h in (p.get("herramientas") or {}).items():
            L.append(f"- {modo}: herramientas {_pct(h.get('tools'))}; código {_pct(h.get('code'))}.")
        for suite, c in (p.get("coste") or {}).items():
            L.append(f"- Coste {suite} ({c.get('config')}, n={c.get('n')}): {c.get('generacion_tok_s') or NO_MEDIDO} tok/s, "
                     f"p50 {c.get('latencia_p50_s') or NO_MEDIDO} s, {c.get('energia_j_media_tarea') or NO_MEDIDO} J/tarea.")
        nom = p.get("contexto_nominal_declarado")
        L.append(f"- Contexto efectivo: {p.get('contexto_efectivo') or NO_MEDIDO}" + (f" (nominal declarado {nom}, no es capacidad medida)." if nom else "."))
        fallos = p.get("fallos_conocidos") or []
        L.append("- Fallos conocidos: " + ("; ".join(fallos[:5]) if fallos else "ninguno registrado en el banco") + ".")
    else:
        L.append("- Banco de Andromeda: no medido.")
    if p.get("sonda_local"):
        s = p["sonda_local"]
        L.append(f"- Medido en este equipo (sonda): herramientas {s.get('tools_rating')}, JSON {s.get('json_ok')}, "
                 f"modo recomendado {s.get('recommended_mode')} ({str(s.get('tested_at') or '')[:10]}).")
    return "\n".join(L)
