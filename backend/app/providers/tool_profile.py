"""tool_profile.py — capacidad de HERRAMIENTAS por modelo, MEDIDA y no deducida del nombre (lote HARNESS-EVIDENCIA).

Mismo patrón que NEW-13 (`core/vision_profile.py`): se separa lo DECLARADO de lo MEDIDO y nunca se da por bueno por el nombre.
  · declarado: `/api/show` → `capabilities` contiene «tools» (None si el runtime no informa);
  · medido: la sonda de fiabilidad (`agent/reliability.py`, `model_profiles.json`: `recommended_mode`, `tools_rating`) y el banco
    multimodelo (`eval/harness_multi.py --apply-proposal` escribe `harness` en la misma ficha: ajustes «propuesto» + `medido`).

`resolve()` da el MODO que usa el bucle y la ETIQUETA que ve el usuario:
  · `native_verified`     «Herramientas nativas (verificado)»
  · `structured_verified` «Herramientas vía JSON estructurado (verificado)»
  · `none`                «Sin herramientas» (medido: ningún modo sirve)
  · `unverified`          «No verificado» (solo declarado, o medido de forma irregular)
Orden del modo: banco (`harness.ajustes.tool_mode`) → sonda (`recommended_mode`) → capacidad declarada → structured.
Regla dura: un modelo cuyo runtime NO declara «tools» nunca recibe herramientas nativas (cae a structured), lo diga quien lo diga.
Además, solo con evidencia en la ficha: temperatura (`harness.ajustes.temperatura`), herramienta de edición preferida
(`harness.ajustes.herramienta_edicion`) y refuerzo del aviso de «promesa sin acción» (`harness.ajustes.refuerzo_promesa`).
"""
from __future__ import annotations

import json
from pathlib import Path

from app.platform_support import paths as _paths

STATUSES = ("native_verified", "structured_verified", "none", "unverified")
VERIFICADO_MIN = 0.80          # éxito medido mínimo para «verificado» (code+tools del banco)
SIN_HERRAMIENTAS_MAX = 0.50    # por debajo, en todos los modos medidos: «sin herramientas»


def _store_path() -> Path:
    return _paths.data_dir() / "model_profiles.json"


def _load(path: Path | None = None) -> dict:
    try:
        d = json.loads((path or _store_path()).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _declared(caps) -> list[str] | None:
    """ModelCaps | lista de capacidades | None → lista declarada (None = el runtime no informa)."""
    if caps is None:
        return None
    if isinstance(caps, (list, tuple, set)):
        return [str(c).lower() for c in caps] or None
    raw = list(getattr(caps, "raw", ()) or ())
    if raw:
        return [str(c).lower() for c in raw]
    return ["tools"] if getattr(caps, "tools", False) else None


def _ajuste(h: dict, k: str):
    a = ((h or {}).get("ajustes") or {}).get(k)
    return a.get("valor") if isinstance(a, dict) else None


def resolve(model: str, caps=None, *, data: dict | None = None, path: Path | None = None, tarea: str = "chat") -> dict:
    """Modo de herramientas a usar y etiqueta con su origen. `caps`: ModelCaps o lista de `/api/show`; `data`: ficha ya cargada;
    `tarea`: «code» usa, si existe, el modo medido SOLO en Code (`tool_mode_code`), que puede diferir del general."""
    from app.providers.tool_reliability import PROBE_VERSION
    p = (data if data is not None else _load(path)).get(model) or {}
    probe = p if p.get("probe_version") == PROBE_VERSION and p.get("recommended_mode") else None
    h = p.get("harness") if isinstance(p.get("harness"), dict) else {}
    declared = _declared(caps)
    declared_tools = None if declared is None else ("tools" in declared)
    medido = {k: v for k, v in (h.get("medido") or {}).items() if isinstance(v, dict) and v.get("exito") is not None}
    origen: list[dict] = []
    if declared is not None:
        origen.append({"k": "declared", "tools": declared_tools})
    if medido or _ajuste(h, "tool_mode") or _ajuste(h, "tool_mode_code"):
        origen.append({"k": "bench", "date": h.get("fecha_banco") or h.get("aplicado"),
                       "modes": {k: {"rate": v.get("exito"), "n": v.get("n")} for k, v in medido.items()}})
    if probe:
        origen.append({"k": "probe", "rating": probe.get("tools_rating"), "mode": probe.get("recommended_mode"), "date": probe.get("tested_at")})

    mode, source, reason = None, None, ""
    clave_modo = "tool_mode_code" if tarea == "code" and _ajuste(h, "tool_mode_code") in ("native", "structured", "text") else "tool_mode"
    if tarea == "code" and h.get("medido_code"):
        medido = {k: v for k, v in h["medido_code"].items() if isinstance(v, dict) and v.get("exito") is not None} or medido
    if _ajuste(h, clave_modo) in ("native", "structured", "text"):
        mode, source = _ajuste(h, clave_modo), "bench"
        reason = str(((h.get("ajustes") or {}).get(clave_modo) or {}).get("motivo") or "banco multimodelo")
    elif probe:
        mode, source, reason = probe["recommended_mode"], "probe", str(probe.get("reason") or "")
    elif declared_tools is not None:
        mode, source = ("native" if declared_tools else "structured"), "declared"
        reason = "capacidad declarada por el runtime" if declared_tools else "el runtime no declara «tools»"
    else:
        mode, source, reason = "structured", "unknown", "sin capacidades declaradas ni medición"
    forced = False
    if modo_seguro(mode, declared_tools) != mode:             # nunca herramientas nativas a quien no las declara
        mode, forced = "structured", True
        reason = "el runtime no declara «tools»: se usa JSON estructurado" + (f" ({reason})" if reason else "")

    def ok(md: str) -> bool:
        if (medido.get(md) or {}).get("exito") is not None:
            return float(medido[md]["exito"]) >= VERIFICADO_MIN
        if source == "bench" and mode == md:
            return True
        return bool(probe and probe.get("recommended_mode") == md and probe.get("tools_rating") == "fiable")
    if medido and all(float(v["exito"]) < SIN_HERRAMIENTAS_MAX for v in medido.values()) and not ok(mode):
        status = "none"
    elif not medido and probe and probe.get("tools_rating") == "no":
        status = "none"
    elif mode == "native" and ok("native"):
        status = "native_verified"
    elif mode == "structured" and ok("structured"):
        status = "structured_verified"
    else:
        status = "unverified"
    fechas = [x for x in (h.get("fecha_banco") or h.get("aplicado"), probe.get("tested_at") if probe else None) if x]
    temp = _ajuste(h, "temperatura")
    edit = _ajuste(h, "herramienta_edicion")
    return {"model": model, "status": status, "mode": mode, "source": source, "forced_structured": forced, "reason": reason,
            "declared_tools": declared_tools, "origin": origen, "measured_at": fechas[0] if fechas else None,
            "temperature": float(temp) if isinstance(temp, (int, float)) else None,
            "edit_tool": edit if edit in ("edit_file", "apply_patch") else None,
            "promesa_refuerzo": bool(_ajuste(h, "refuerzo_promesa")),
            # HARNESS-RONDA2 (solo con evidencia del banco en la ficha):
            "tool_prune_k": int(_ajuste(h, "poda_herramientas")) if isinstance(_ajuste(h, "poda_herramientas"), (int, float)) and _ajuste(h, "poda_herramientas") > 0 else None,
            "json_retry_max": 2 if (_ajuste(h, "reintento_json") or _ajuste(h, "recordatorio_formato")) else 1,
            "gramatica_args": bool(_ajuste(h, "gramatica_args")),
            # LOTE-R5-EVAL: modo para seguir tras contenido no confiable (solo «structured», solo con evidencia del banco)
            "modo_no_confiable": "structured" if _ajuste(h, "modo_no_confiable") == "structured" else None,
            # TC-FAM (1-dic): hipótesis por familia, NUNCA decide el modo (lo decide lo medido); None si apagado o familia desconocida
            "familia": __import__("app.providers.family_profile", fromlist=["perfil"]).perfil(model)}


def modo_seguro(mode: str, declared_tools: bool | None) -> str:
    """MEJORAS-R5: nunca herramientas nativas a un modelo cuyo runtime NO declara «tools» (None = no informa: se respeta)."""
    return "structured" if mode == "native" and declared_tools is False else mode


def edit_hint(edit_tool: str | None) -> str:
    """Capa de sistema corta con la herramienta de edición que el banco midió mejor para este modelo ("" si no hay evidencia)."""
    if edit_tool == "apply_patch":
        return ("Para modificar archivos existentes usa preferentemente apply_patch (diff unificado): con este modelo edit_file falla "
                "más a menudo (medido en el banco).")
    if edit_tool == "edit_file":
        return ("Para modificar archivos existentes usa preferentemente edit_file (buscar y reemplazar): con este modelo apply_patch "
                "falla más a menudo (medido en el banco).")
    return ""
