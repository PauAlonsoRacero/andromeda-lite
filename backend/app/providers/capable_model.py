"""capable_model.py — si el modelo elegido NO sirve para la tarea (herramientas, imágenes), usar uno COMPATIBLE ya descargado.

Lite tiene UN modelo residente. Antes, un modelo «solo chat» (medido sin herramientas) solo producía un aviso con sugerencias y la tarea
seguía sin herramientas. Ahora el harness cambia, por una vez y de forma explicable, al mejor modelo INSTALADO que sí las admite.

Reglas (deterministas, sin red y sin LLM; la autoridad no es del modelo):
  · Solo se cambia si el modelo actual es INCOMPATIBLE: clase «solo_chat» medida, o Ollama no declara «tools» y no está adaptado.
    Un modelo «compatible» sin medir (declara «tools») NO se cambia: funciona.
  · Candidatos: solo los INSTALADOS, locales (nunca …-cloud), no embeddings, no de decisión, y con EVIDENCIA de herramientas:
    adaptado (medido) > compatible medido > declarado por la biblioteca/catálogo. Nunca uno medido como «solo chat».
  · Si la tarea lleva imágenes, el candidato debe admitir visión.
  · Desempate: más cerca en tamaño del modelo actual (no sube a un 120B por sorpresa), luego el que cabe en la memoria, luego el nombre.
  · Se cambia UNA vez por tarea; el modelo que el usuario eligió en la interfaz no se toca (la tarea siguiente vuelve a evaluarse).
  · Apagado con ANDROMEDA_AUTO_TOOL_MODEL=0 o `lock_model: true` en la petición.
El aviso lleva el motivo en llano; el registro nunca lleva contenido del usuario.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable

_CLOUD = re.compile(r"(?:[-:]cloud)$", re.I)
# Modelos de DECISIÓN (API /v1/systemone): no chatean ni llaman herramientas aunque estén instalados y declaren capacidades raras.
_DECISION = re.compile(r"^(?:d[0-9]|pplx-decider|nimble|clef|tev1|strands-decider|autotrust-jev|laya|kev)(?:[-:]|$)", re.I)
_RANGO = {"adaptado": 3, "compatible_medido": 2, "declarado": 1}
_PORQUE = {"solo_chat": "está medido como solo chat (no puede usar herramientas)",
           "sin_tools_declaradas": "no declara herramientas y no está adaptado"}
_EVID = {"adaptado": "adaptado y verificado", "compatible_medido": "medido compatible", "declarado": "declara herramientas"}


def activo() -> bool:
    return os.environ.get("ANDROMEDA_AUTO_TOOL_MODEL", "").strip().lower() not in ("0", "false", "no", "off")


def _norm(n: str) -> str:
    n = str(n or "").strip().lower()
    return n[:-7] if n.endswith(":latest") else n


def incompatible(clase: dict | None) -> str:
    """Motivo (clave estable) por el que el modelo actual no sirve para usar herramientas; '' si sirve."""
    c = clase or {}
    if c.get("class") == "solo_chat":
        return "solo_chat"
    if c.get("declared_tools") is False and c.get("class") != "adaptado":
        return "sin_tools_declaradas"
    return ""


def _memoria_gb(m: str, catalogo: dict[str, dict]) -> float | None:
    f = catalogo.get(_norm(m))
    if not f:
        return None
    try:
        from app.models.catalog import enrich_model
        return float(enrich_model(f)["vram_estimated_gb"])
    except Exception:                                   # noqa: BLE001
        return None


def _params(m: str, catalogo: dict[str, dict]) -> float | None:
    f = catalogo.get(_norm(m))
    if f and f.get("params_b"):
        return float(f["params_b"])
    mt = re.search(r"(\d+(?:\.\d+)?)b\b", _norm(m))
    return float(mt.group(1)) if mt else None


def candidatos(actual: str, instalados: list[str], *, datos: dict, catalogo: dict[str, dict], necesita_vision: bool = False,
               memoria_gb: float | None = None, clasificar: Callable[[str], dict] | None = None,
               es_embedding: Callable[[str], bool] | None = None, es_vision: Callable[[str], bool] | None = None,
               tools_declaradas: Callable[[str], bool] | None = None) -> list[dict]:
    """Instalados que SÍ sirven, de mejor a peor. Cada uno: {model, evidencia, rango, dist, gb}."""
    if es_embedding is None:
        from app.providers.single_model import is_embedding as es_embedding
    if es_vision is None:
        from app.providers.vision import is_vision_model as es_vision
    if tools_declaradas is None:
        from app.models.catalog import supports_tools as tools_declaradas
    if clasificar is None:
        from app.providers import model_class

        def clasificar(m: str) -> dict:
            return model_class.classify(m, None, data=datos)
    p_act = _params(actual, catalogo)
    out = []
    for m in dict.fromkeys(instalados or []):
        if _norm(m) == _norm(actual) or _CLOUD.search(m) or es_embedding(m):
            continue
        fic = catalogo.get(_norm(m)) or {}
        if "decision" in (fic.get("tags") or []) or _DECISION.search(m):
            continue
        try:
            k = clasificar(m) or {}
        except Exception:                               # noqa: BLE001
            k = {}
        if k.get("class") == "solo_chat":
            continue
        if k.get("class") == "adaptado":
            ev = "adaptado"
        elif k.get("tools_status") in ("native_verified", "structured_verified"):
            ev = "compatible_medido"
        elif tools_declaradas(m):
            ev = "declarado"
        else:
            continue                                     # sin evidencia de herramientas: no se ofrece
        if necesita_vision and not (es_vision(m) or "vision" in (fic.get("tags") or [])):
            continue
        gb = _memoria_gb(m, catalogo)
        if memoria_gb is not None and gb is not None and gb > memoria_gb * 0.9:
            continue                                     # no cabe: peor que no cambiar
        p = _params(m, catalogo)
        dist = abs((p or 0) - (p_act or p or 0))
        out.append({"model": m, "evidencia": ev, "rango": _RANGO[ev], "dist": dist, "gb": gb})
    out.sort(key=lambda x: (-x["rango"], x["dist"], x["gb"] if x["gb"] is not None else 999.0, x["model"]))
    return out


def elegir(actual: str, instalados: list[str], *, clase_actual: dict | None, **kw: Any) -> dict | None:
    """Decisión completa: None si no hay que cambiar o no hay candidato; si no, {from, to, reason, evidence, key, text}."""
    if not activo():
        return None
    motivo = incompatible(clase_actual)
    if not motivo:
        return None
    c = candidatos(actual, instalados, **kw)
    if not c:
        return None
    b = c[0]
    nuevo = b["model"]
    return {"from": actual, "to": nuevo, "reason": motivo, "evidence": b["evidencia"], "key": "model_auto_switch",
            "text": f"«{actual}» {_PORQUE[motivo]}: esta tarea usa «{nuevo}» ({_EVID[b['evidencia']]}, ya descargado). "
                    "Tu selección no cambia."}


def mayor_local(actual: str, instalados: list[str], *, datos: dict, catalogo: dict[str, dict], **kw: Any) -> dict | None:
    """DC-06: el siguiente modelo local MAYOR con evidencia de herramientas (mismo filtrado que ``candidatos``) para la cascada
    pequeño -> mayor. None si el interruptor ANDROMEDA_DECISION_GUARANTEES está apagado o no hay uno mayor instalado.
    No decide CUÁNDO escalar (eso lo fija el umbral con garantía + la medición): solo QUÉ modelo sería."""
    if os.environ.get("ANDROMEDA_DECISION_GUARANTEES", "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    p_act = _params(actual, catalogo)
    if p_act is None:
        return None
    mayores = [c for c in candidatos(actual, instalados, datos=datos, catalogo=catalogo, **kw)
               if (_params(c["model"], catalogo) or 0) > p_act]
    if not mayores:
        return None
    mayores.sort(key=lambda x: (-x["rango"], x["dist"], x["model"]))
    return mayores[0]



# ── 15-dic · tarea de VARIOS PASOS en un modelo PEQUEÑO → uno mayor ya descargado ────────────────────────────────────────────
# Los problemas con varios datos, condiciones y pasos (core/multistep) son justo donde los modelos pequeños fallan. Si el modelo de
# la tarea lo eligió Andromeda (no la persona) y es pequeño, se usa para ESA tarea el siguiente modelo mayor instalado que cabe en
# memoria y tiene evidencia de herramientas. Umbrales HIPÓTESIS (calibrar con la batería «multistep» del diagnóstico avanzado).
PEQUENO_B = 9.0          # ≤ 9B de parámetros: «pequeño» para enunciados de varios pasos
OBJETIVO_B = 14.0        # se prefiere el menor modelo instalado de al menos ~14B (más no hace falta y tarda más en cargar)


def varios_pasos_activo() -> bool:
    return os.environ.get("ANDROMEDA_MULTISTEP_BIGGER", "").strip().lower() not in ("0", "false", "no", "off")


def mayor_para_varios_pasos(actual: str, instalados: list[str], *, prompt: str, datos: dict, catalogo: dict[str, dict],
                            **kw: Any) -> dict | None:
    """{from, to, reason, evidence, key, text} o None. Solo si el enunciado es de varios pasos y `actual` es pequeño."""
    if not varios_pasos_activo():
        return None
    from app.providers import multistep
    n = multistep.signals(prompt)
    if n < multistep.THRESHOLD:
        return None
    p_act = _params(actual, catalogo)
    if p_act is None or p_act > PEQUENO_B:
        return None
    mayores = [c for c in candidatos(actual, instalados, datos=datos, catalogo=catalogo, **kw)
               if (_params(c["model"], catalogo) or 0) > p_act]
    if not mayores:
        return None
    pm = {c["model"]: _params(c["model"], catalogo) or 0 for c in mayores}
    # primero los que llegan al objetivo (el menor de ellos); si ninguno llega, el mayor disponible; a igualdad, mejor evidencia
    mayores.sort(key=lambda c: (pm[c["model"]] < OBJETIVO_B, pm[c["model"]] if pm[c["model"]] >= OBJETIVO_B else -pm[c["model"]], -c["rango"], c["model"]))
    b = mayores[0]
    return {"from": actual, "to": b["model"], "reason": "varios_pasos", "evidence": b["evidencia"], "key": "model_auto_switch",
            "text": f"La tarea tiene varios pasos o condiciones ({n} señales) y «{actual}» es un modelo pequeño: esta tarea usa "
                    f"«{b['model']}» ({_EVID[b['evidencia']]}, ya descargado). Tu selección no cambia."}
