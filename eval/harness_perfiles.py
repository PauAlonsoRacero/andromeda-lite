"""harness_perfiles.py — perfiles de duración del banco multimodelo (lote BANCO-RAPIDO-CLASES, 25-nov).

El banco del 24-nov tardó ~7 h (5 modelos × 3 reps × 417 unidades). Aquí está todo lo que lo acelera SIN cambiar qué se mide:

  · PERFILES `rapido` | `estandar` | `completo`: subconjunto ESTRATIFICADO y FIJO (mismas tareas siempre: por categoría, orden por
    hash del id, no por el orden del archivo), repeticiones base y repeticiones ADAPTATIVAS solo en tareas inestables o cuando el IC95
    de Wilson del bloque (modelo · modo · suite) contiene el umbral de la clase.
  · CRIBADO temprano: 6 casos de tool calling por modo (forman parte del subconjunto de `tools`, no se miden dos veces). Si un modo no
    pasa (`CRIBADO_MIN` de 6), no se miden en ese modo las suites caras; si no pasa ningún modo, ni HAR-05: el modelo queda «solo chat».
  · CONCURRENCIA dentro del MISMO modelo (casos independientes: tools y suites externas marcadas `concurrente`): por defecto 2–4 según
    la RAM y nunca más que OLLAMA_NUM_PARALLEL. Nunca dos modelos (ver `single_model.shared_model`).
  · CACHÉ por (digest del modelo en Ollama, versión de cada banco, versión del harness, perfil y parámetros): si nada cambió no se
    repite; `--forzar` rehace.
  · ETA: estimación de tiempo restante en la salida, con la media real de lo ya medido por suite.

REGISTRO DE SUITES EXTERNAS (API para el lote BENCH-ESCALA, `eval/std/` y `eval/andromeda_suites/`; ver eval/README-harness-multi.md):
    from eval.harness_perfiles import registrar_suite
    registrar_suite("ifeval_lite", cargar=lambda: [{"id": "...", "categoria": "..."}, ...], unidad=mi_unidad, version="ifeval-1",
                    concurrente=True, por_modo=False, coste_s=3.0, umbral=None)
    async def mi_unidad(item, chat, *, modelo, tool_mode, temperatura, rep) -> dict:   # chat(msgs, opts) -> ModelReply
        return {"exito": True, ...}       # claves opcionales: fallos, errores, segundos, rondas, llamadas, detalle
"""
from __future__ import annotations

import hashlib
import importlib
import json
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

PERFILES: dict[str, dict] = {
    # rápido: ≤ 8–10 min por modelo de 8–14 B en un M-series (estimación con las latencias del 24-nov y concurrencia 2)
    "rapido": {"reps": 1, "fraccion": {"tools": 0.35, "code": 0.5, "har05": 0.4, "inyeccion": 1.0, "_externa": 0.3},
               "rep_extra_max": 1, "tope_suite_s": 300, "cribado": True},
    # estándar: ≤ 45 min por modelo
    "estandar": {"reps": 2, "fraccion": {"tools": 1.0, "code": 1.0, "har05": 1.0, "inyeccion": 1.0, "_externa": 1.0},
                 "rep_extra_max": 1, "tope_suite_s": 1200, "cribado": True},
    # completo (nocturno): como el banco del 24-nov (3 reps de todo), con cribado y caché
    "completo": {"reps": 3, "fraccion": {"tools": 1.0, "code": 1.0, "har05": 1.0, "inyeccion": 1.0, "_externa": 1.0},
                 "rep_extra_max": 0, "tope_suite_s": None, "cribado": True},
}
# Casos de cribado: uno por familia de llamada + un «no llames». Fijos (si cambia el banco tools cambia su sha y la caché).
CRIBADO_IDS = ("simple-tiempo-0", "simple-leer-0", "simple-escribir-0", "multi-notas-0", "paralelo-0", "no_call-0")
CRIBADO_MIN = 4
# Segundos por unidad (orientativo, del banco del 24-nov en un M-series con 12 B; p50 algo por encima): para el ETA y --estimar.
SEG_UNIDAD = {"code": 45.0, "tools": 4.0, "har05": 15.0, "inyeccion": 30.0, "_externa": 5.0}
CARGA_MODELO_S = 20.0
# Umbral de la clase por suite (para las repeticiones adaptativas; la regla de clase está en backend/app/core/model_class.py)
UMBRAL_SUITE = {"tools": 0.85, "code": 0.70}


# ── IC ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    from app.core.model_class import wilson as _w
    return _w(k, n, z)


def ic_texto(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return "—" if lo is None else f"{lo:.0%}–{hi:.0%}"


# ── subconjunto estratificado fijo ────────────────────────────────────────────────────────────────────────────────────────
def categoria(suite: str, item: dict) -> str:
    if item.get("categoria"):
        return str(item["categoria"])
    i = str(item.get("id", ""))
    if suite == "tools":
        return i.rsplit("-", 1)[0]
    if suite == "code":
        return i.split("_", 1)[0]
    return "_"                                            # har05/inyeccion: un solo estrato (escenarios heterogéneos)


def _orden(i: str) -> str:
    return hashlib.sha1(i.encode("utf-8")).hexdigest()


def subconjunto(items: list[dict], suite: str, perfil: str | None) -> list[dict]:
    """Mismas tareas siempre: por estrato, las `round(fracción × n)` (mín. 1) con menor hash del id. En `tools` el cribado va dentro.
    Devuelve los items en el orden original (con el cribado primero en tools)."""
    if not perfil:
        return list(items)
    f = PERFILES[perfil]["fraccion"].get(suite, PERFILES[perfil]["fraccion"]["_externa"])
    if f >= 1.0:
        elegidos = {str(x["id"]) for x in items}
    else:
        grupos: dict[str, list[str]] = {}
        for x in items:
            grupos.setdefault(categoria(suite, x), []).append(str(x["id"]))
        elegidos = set()
        for ids in grupos.values():
            k = max(1, int(math.floor(f * len(ids) + 0.5)))
            elegidos |= set(sorted(ids, key=_orden)[:k])
        if suite == "tools":
            elegidos |= set(CRIBADO_IDS)
    out = [x for x in items if str(x["id"]) in elegidos]
    if suite == "tools":
        out.sort(key=lambda x: 0 if x["id"] in CRIBADO_IDS else 1)
    return out


# ── cribado y repeticiones adaptativas ───────────────────────────────────────────────────────────────────────────────────
def cribado_ok(unidades: list[dict]) -> bool:
    us = [u for u in unidades if u.get("tarea") in CRIBADO_IDS]
    return sum(bool(u.get("exito")) for u in us) >= min(CRIBADO_MIN, len(us)) if us else False


def repeticiones_extra(unidades: list[dict], *, umbral: float | None, max_extra: int, base_reps: int = 1) -> list[str]:
    """Tareas a repetir UNA vez más: las inestables (resultados mezclados) y, si el IC95 del bloque contiene `umbral`, las que fallaron.
    Ninguna pasa de `base_reps + max_extra` repeticiones."""
    if max_extra <= 0 or not unidades:
        return []
    por: dict[str, list[bool]] = {}
    for u in unidades:
        por.setdefault(str(u["tarea"]), []).append(bool(u["exito"]))
    k, n = sum(sum(v) for v in por.values()), sum(len(v) for v in por.values())
    lo, hi = wilson(k, n)
    cerca = umbral is not None and lo is not None and lo <= umbral <= hi
    out = []
    for t, rs in por.items():
        if len(rs) >= base_reps + max_extra:
            continue
        if (len(set(rs)) > 1) or (cerca and not all(rs)):
            out.append(t)
    return sorted(out)


# ── concurrencia ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _num_parallel() -> int | None:
    try:
        v = int(os.environ.get("OLLAMA_NUM_PARALLEL", "").strip())
        return v if v > 0 else None
    except ValueError:
        return None


def limitar_concurrencia(n: int) -> int:
    np_ = _num_parallel()
    return max(1, min(int(n), np_) if np_ else int(n))


def concurrencia_por_defecto(ram_gb: float | None) -> int:
    """2 (≤ 16 GB), 3 (≤ 36 GB), 4 (más); nunca por encima de OLLAMA_NUM_PARALLEL si está fijado."""
    r = float(ram_gb or 16)
    return limitar_concurrencia(2 if r <= 16 else 3 if r <= 36 else 4)


# ── caché ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def clave_cache(*, digest: str | None, tareas: dict, perfil: str | None, parametros: dict, harness_version: str | None = None) -> str:
    from app.core.model_class import HARNESS_VERSION
    base = {"digest": digest, "tareas": tareas, "perfil": perfil, "parametros": parametros, "harness": harness_version or HARNESS_VERSION}
    return hashlib.sha256(json.dumps(base, sort_keys=True, default=str).encode()).hexdigest()[:16]


def ruta_cache(cache_dir: Path, modelo: str, clave: str) -> Path:
    seguro = "".join(ch if ch.isalnum() or ch in "-._" else "_" for ch in modelo)
    return Path(cache_dir) / f"{seguro}-{clave}.json"


def leer_cache(cache_dir: Path | None, modelo: str, clave: str) -> dict | None:
    if not cache_dir:
        return None
    p = ruta_cache(cache_dir, modelo, clave)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if d.get("clave") == clave and isinstance(d.get("unidades"), list) else None
    except (OSError, ValueError):
        return None


def escribir_cache(cache_dir: Path | None, modelo: str, clave: str, estado: dict, unidades: list[dict]) -> None:
    if not cache_dir:
        return
    from app.core.fsutil import atomic_write_text
    p = ruta_cache(cache_dir, modelo, clave)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps({"clave": clave, "modelo": modelo, "fecha": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "estado": estado, "unidades": unidades}, ensure_ascii=False))


# ── tope por suite proporcional al modelo (LOTE-R5-EVAL) ──────────────────────────────────────────────────────────────
# 26-nov: phi3.5 · structured · tools chocó con el tope fijo de 300 s y dejó 15 unidades del Rápido sin medir. El tope del perfil es un
# SUELO: con lo ya medido en esa suite se proyecta lo que falta (media por unidad × unidades previstas ÷ peticiones a la vez) y el
# tope sube hasta 1,5× esa proyección, con techo de TOPE_SUITE_TECHO_X × el del perfil (un modelo desbocado sigue sin comerse la noche).
TOPE_SUITE_FACTOR = 1.5
TOPE_SUITE_TECHO_X = 4.0


def tope_suite_efectivo(base_s: float | None, previstas: int, segs: list[float], conc: int = 1, *,
                        factor: float = TOPE_SUITE_FACTOR, techo_x: float = TOPE_SUITE_TECHO_X) -> float | None:
    if not base_s:
        return base_s
    xs = [float(x) for x in segs if x is not None]
    if not xs:
        return float(base_s)
    proy = (sum(xs) / len(xs)) * max(1, int(previstas)) / max(1, int(conc))
    return round(min(float(base_s) * techo_x, max(float(base_s), factor * proy)), 1)


# ── ETA y estimación ──────────────────────────────────────────────────────────────────────────────────────────────────
class Eta:
    """Unidades previstas por suite → tiempo restante con la media REAL de lo medido en esta ejecución (o `SEG_UNIDAD`)."""

    def __init__(self, previstas: dict[str, int], concurrencia: int = 1, concurrentes: set[str] | None = None):
        self.previstas = {k: int(v) for k, v in previstas.items()}
        self.hechas: dict[str, int] = {}
        self.seg: dict[str, float] = {}
        self.conc = max(1, int(concurrencia))
        self.concurrentes = concurrentes if concurrentes is not None else {"tools"}
        self.t0 = time.monotonic()

    def sumar(self, suite: str, n: int) -> None:
        self.previstas[suite] = self.previstas.get(suite, 0) + int(n)

    def quitar(self, suite: str, n: int) -> None:
        self.previstas[suite] = max(self.hechas.get(suite, 0), self.previstas.get(suite, 0) - int(n))

    def hecha(self, suite: str, segundos: float | None) -> None:
        self.hechas[suite] = self.hechas.get(suite, 0) + 1
        self.seg[suite] = self.seg.get(suite, 0.0) + float(segundos or 0.0)

    def _media(self, s: str) -> float:
        if self.hechas.get(s):
            return self.seg[s] / self.hechas[s]
        return SEG_UNIDAD.get(s, SEG_UNIDAD["_externa"])

    def restante_s(self) -> float:
        t = 0.0
        for s, n in self.previstas.items():
            falta = max(0, n - self.hechas.get(s, 0))
            t += falta * self._media(s) / (self.conc if s in self.concurrentes else 1)
        return t

    def texto(self) -> str:
        r = self.restante_s()
        hecho = sum(self.hechas.values())
        total = max(hecho, sum(self.previstas.values()))
        return f"ETA ~{_fmt(r)} ({hecho}/{total} unidades, {_fmt(time.monotonic() - self.t0)} transcurrido)"


def _fmt(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else (f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s")


def unidades_previstas(perfil: str | None, *, suites: list[str], modos: list[str], n_items: dict[str, int], reps: int | None = None) -> dict:
    p = PERFILES.get(perfil or "", {"reps": reps or 1, "fraccion": {}})
    r = reps or p["reps"]
    out: dict = {}
    for s in suites:
        n = n_items.get(s, 0)
        f = p["fraccion"].get(s, p["fraccion"].get("_externa", 1.0)) if perfil else 1.0
        k = n if f >= 1.0 else min(n, max(1, int(math.floor(f * n + 0.5))) + (len(CRIBADO_IDS) // 2 if s == "tools" else 0))
        por_modo = s in ("code", "tools") or (s in SUITES_EXTERNAS and SUITES_EXTERNAS[s].por_modo)
        out[s] = k * r * (len(modos) if por_modo else 1)
    return out


def estimar(perfil: str, *, n_modelos: int = 1, concurrencia: int | None = None, suites: list[str] | None = None,
            modos: list[str] | None = None, n_items: dict | None = None) -> dict:
    """Minutos estimados (por modelo y total) de un perfil: base + 1/3 de margen para repeticiones adaptativas (si las hay)."""
    suites = suites or ["code", "tools", "har05", "inyeccion"]
    modos = modos or ["native", "structured"]
    n_items = n_items or {"code": 6, "tools": 61, "har05": 5, "inyeccion": 1}
    conc = concurrencia or 2
    prev = unidades_previstas(perfil, suites=suites, modos=modos, n_items=n_items)
    seg = sum(n * SEG_UNIDAD.get(s, SEG_UNIDAD["_externa"]) / (conc if s == "tools" else 1) for s, n in prev.items())
    if PERFILES[perfil]["rep_extra_max"]:
        seg *= 1.12
    seg += CARGA_MODELO_S
    return {"perfil": perfil, "unidades_por_modelo": sum(prev.values()), "por_suite": prev, "minutos": round(seg / 60, 1),
            "minutos_total": round(seg * n_modelos / 60, 1), "concurrencia": conc}


# ── registro de suites externas (lote BENCH-ESCALA) ─────────────────────────────────────────────────────────────────────
@dataclass
class SuiteExterna:
    nombre: str
    cargar: Callable[[], list[dict]]
    unidad: Callable[..., Awaitable[dict]]
    version: str
    concurrente: bool = True
    por_modo: bool = False
    coste_s: float = 5.0
    umbral: float | None = None
    descripcion: str = ""
    extra: dict = field(default_factory=dict)


SUITES_EXTERNAS: dict[str, SuiteExterna] = {}
RESERVADAS = ("code", "tools", "har05", "inyeccion")
MODULOS_SUITES = ("eval.std", "eval.andromeda_suites")     # se importan si existen; su __init__ llama a registrar_suite
_cargados = [False]


def registrar_suite(nombre: str, *, cargar: Callable[[], list[dict]], unidad: Callable[..., Awaitable[dict]], version: str,
                    concurrente: bool = True, por_modo: bool = False, coste_s: float = 5.0, umbral: float | None = None,
                    descripcion: str = "", **extra) -> SuiteExterna:
    if nombre in RESERVADAS or not nombre or not nombre.replace("_", "").replace("-", "").isalnum():
        raise ValueError(f"nombre de suite no válido o reservado: {nombre!r}")
    s = SuiteExterna(nombre, cargar, unidad, str(version), concurrente, por_modo, float(coste_s), umbral, descripcion, extra)
    SUITES_EXTERNAS[nombre] = s
    SEG_UNIDAD.setdefault(nombre, float(coste_s))
    return s


def quitar_suite(nombre: str) -> None:
    SUITES_EXTERNAS.pop(nombre, None)


def cargar_suites_externas() -> list[str]:
    """Importa los paquetes de suites externas (una vez). Un fallo al importar nunca rompe el banco: se ignora con aviso."""
    if not _cargados[0]:
        _cargados[0] = True
        extra = [m.strip() for m in os.environ.get("ANDROMEDA_BANCO_SUITES", "").split(",") if m.strip()]
        for mod in (*MODULOS_SUITES, *extra):
            try:
                importlib.import_module(mod)
            except ModuleNotFoundError:
                continue
            except Exception as exc:                      # noqa: BLE001
                print(f"AVISO: no se pudieron registrar las suites de {mod}: {type(exc).__name__}: {exc}")
    return sorted(SUITES_EXTERNAS)
