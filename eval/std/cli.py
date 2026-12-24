"""`python -m eval.std` — ejecuta la escala pública + las suites de Andromeda con modelos locales y guarda
`eval/results/escala-<fecha>.json` (después: `python -m eval.scorecard` para el marcador .md/.json).

  python -m eval.std --plan                                         # qué entra en cada perfil y cuánto tardaría (estimado)
  python -m eval.std --models qwen3:8b,gemma3:12b                   # perfil «rapido»: IFEval, BFCL, GSM8K, MMLU-Pro + Andromeda
  python -m eval.std --models qwen3:8b --perfil estandar --num-ctx 32768
  python -m eval.std --models qwen3:8b --bench gpqa_diamond,math500 --perfil completo
  python -m eval.std --models qwen3:8b --incluir terminal_bench     # opcionales pesados (Docker), apagados por defecto

Modelos uno detrás de otro (Lite: un solo LLM activo; antes de cada uno se descarga el anterior de Ollama). Temperatura 0.
REANUDABLE: guarda tras cada benchmark; relanzar la MISMA orden salta lo ya medido con el mismo dataset (huella) y perfil.
Sin datasets descargados cada benchmark queda «no disponible: ejecuta descargar-benchmarks»; el resto sigue.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Callable

RAIZ = Path(__file__).resolve().parents[2]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eval.std import registry as R  # noqa: E402
from eval.std.runners import Ctx, no_disponible  # noqa: E402

RESULTADOS = RAIZ / "eval" / "results"
VERSION = 1


def _guardar(p: Path, obj: dict) -> None:
    try:
        from app.core.fsutil import atomic_write_text
    except Exception:                                 # noqa: BLE001
        def atomic_write_text(q, t):
            Path(q).write_text(t, encoding="utf-8")
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=1))


def _cortes() -> dict:
    try:
        d = json.loads((RAIZ / "eval" / "std" / "cortes_modelos.json").read_text(encoding="utf-8"))
        return {k: v.get("corte") for k, v in d.get("modelos", {}).items() if isinstance(v, dict) and v.get("corte")}
    except (OSError, ValueError):
        return {}


def texto_plan(perfil: str, ids=None, incluir=None) -> str:
    R.cargar_todo()
    filas = R.plan(perfil, ids, incluir=incluir)
    L = [f"Perfil «{perfil}» (coste estimado por modelo; hipótesis 7–14 B en M-series):"]
    total = 0
    for f in filas:
        b = R.REGISTRO[f["id"]]
        n = "todos" if f["n"] is None else f["n"]
        c = "?" if f["coste_s"] is None else f"{f['coste_s'] / 60:.0f} min"
        if b.seg_por_item == 0:
            n, c = "lee", "0 min"
        total += f["coste_s"] or 0
        L.append(f"  {b.seccion:<9} {b.id:<20} ítems={n!s:<6} ~{c:<8} {'(opcional pesado) ' if b.opcional else ''}{b.metodo}")
    L.append(f"  total ≈ {total / 60:.0f} min por modelo (sin contar «todos»)")
    return "\n".join(L)


async def ejecutar(modelos: list[str], perfil: str, *, fabrica: Callable[[str], Callable], ids=None, incluir=None,
                   opciones: dict | None = None, salida: Path | None = None, base_datos: Path | None = None,
                   previo: dict | None = None, preparar_modelo: Callable[[str], dict] | None = None, monitor=None,
                   log: Callable[[str], None] = print, plan_items: list[dict] | None = None) -> dict:
    """`plan_items` (EVALUAR-MODOS, `python -m eval.evaluar`): plan explícito [{"id", "n", "opciones": {...}, "no_disponible": motivo}]
    en lugar del perfil del catálogo; `opciones` de cada entrada solo valen para ese benchmark."""
    R.cargar_todo()
    plan = plan_items if plan_items is not None else R.plan(perfil, ids, incluir=incluir)
    try:
        from eval.harness_multi import hardware
        hw = hardware()
    except Exception:                                 # noqa: BLE001
        hw = {}
    res = previo or {"version": VERSION, "fecha": time.strftime("%Y-%m-%d %H:%M"), "perfil": perfil, "hardware": hw, "modelos": {}}
    cortes = _cortes()
    for m in modelos:
        ficha = preparar_modelo(m) if preparar_modelo else {}
        bloque = res["modelos"].setdefault(m, {"ficha": ficha, "benchmarks": {}})
        if ficha.get("no_instalado"):
            log(f"{m}: no instalado, se salta")
            continue
        chat = fabrica(m)
        for f in plan:
            b = R.REGISTRO[f["id"]]
            hecho = bloque["benchmarks"].get(b.id)
            if hecho and hecho.get("estado") == "ok" and hecho.get("perfil") == perfil and hecho.get("n_pedido") == f["n"]:
                log(f"{m} · {b.id}: ya medido, se salta")
                continue
            op = {**(opciones or {}), **(f.get("opciones") or {})}
            op.setdefault("corte", cortes.get(m))
            if "vision_verificada" not in op:
                from eval.std.runners import vision_verificada
                op["vision_verificada"] = vision_verificada(m)
            if not op.get("num_ctx") and ficha.get("contexto_cargado"):
                op["num_ctx"] = ficha["contexto_cargado"]
            ctx = Ctx(modelo=m, chat=chat, perfil=perfil, n=f["n"], base_datos=base_datos, opciones=op, log=lambda s: None)
            log(f"{m} · {b.id} ({'todos' if f['n'] is None else f['n']} ítems)…")
            t0 = time.monotonic()
            try:
                if f.get("no_disponible"):
                    r = no_disponible(b, ctx, f["no_disponible"])
                else:
                    r = await b.ejecutar(b, ctx)
            except Exception as exc:                  # noqa: BLE001 — un benchmark roto no tumba la ejecución
                r = no_disponible(b, ctx, f"error: {type(exc).__name__}: {str(exc)[:200]}")
                r["estado"] = "error"
                from eval.andromeda_suites.comun import es_no_admite_tools
                if es_no_admite_tools(exc):           # LOTE-R5-EVAL: el runtime rechaza las nativas → no mide al modelo (no es 0 %)
                    r["estado"] = "no_aplicable"
                    r["motivo"] = f"no aplicable: el runtime no admite herramientas nativas para {m} ({str(exc)[:120]})"
            if monitor is not None:
                try:
                    from eval.harness_multi import recursos_unidad
                    r["recursos"] = recursos_unidad(monitor.resumen(t0, time.monotonic()), {"inferencia": r.get("inferencia") or {}})
                    from eval.harness_multi import metricas_energia
                    r["recursos"].update(metricas_energia(r["recursos"], r.get("inferencia"), r.get("n_items") or 1))
                except Exception:                     # noqa: BLE001
                    pass
            r["n_pedido"] = f["n"]
            if ficha.get("cuantizacion"):
                r.setdefault("avisos", []).insert(0, f"Cuantización local: {ficha['cuantizacion']}.")
            bloque["benchmarks"][b.id] = r
            log(f"   → {r['estado']}: {r.get('puntuacion')} {r.get('motivo') or ''}")
            if salida:
                _guardar(salida, res)
    return res


def _fabrica_ollama(base: str, num_ctx: int | None, temperatura: float):
    def f(modelo):
        from app.inference.backend import OllamaBackend
        op = {"temperature": temperatura}
        if num_ctx:
            op["num_ctx"] = int(num_ctx)
        return OllamaBackend(base, modelo, timeout=1800, options=op).chat
    return f


def _preparar_ollama(base: str):
    def f(modelo):
        from eval import harness_multi as H
        try:
            import httpx
            tags = {t.get("name"): t for t in httpx.get(f"{base}/api/tags", timeout=10, trust_env=False).json().get("models", [])}
        except Exception:                             # noqa: BLE001
            tags = {}
        if tags and modelo not in tags:
            return {"no_instalado": True}
        for otro in H.ollama_cargados(base) or []:      # Lite: un solo LLM a la vez
            if otro != modelo:
                H.ollama_liberar(base, otro)
        return H.ficha_modelo(base, modelo, tags.get(modelo))
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.std", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="")
    ap.add_argument("--perfil", default="rapido", choices=R.PERFILES)
    ap.add_argument("--bench", default="", help="solo estos ids (coma)")
    ap.add_argument("--incluir", default="", help="opcionales pesados a incluir (coma)")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--num-ctx", type=int, default=0)
    ap.add_argument("--temperatura", type=float, default=0.0)
    ap.add_argument("--think", default="", help="nivel de razonamiento para modelos que «piensan» (low|medium|high)")
    ap.add_argument("--usuario-tau2", default="", help="modelo FIJO para el simulador de usuario de τ²-bench (por defecto, el mismo)")
    ap.add_argument("--permitir-sin-aislamiento", action="store_true", help="NO recomendado: ejecutar código generado sin sandbox")
    ap.add_argument("--monitor", action="store_true", help="energía/CPU/GPU por benchmark (eval.monitor)")
    ap.add_argument("--salida", default="")
    ap.add_argument("--plan", action="store_true")
    a = ap.parse_args(argv)
    ids = [x for x in a.bench.split(",") if x] or None
    incl = [x for x in a.incluir.split(",") if x] or None
    if a.plan or not a.models:
        for p in R.PERFILES:
            print(texto_plan(p, ids, incl) + "\n")
        return 0
    salida = Path(a.salida) if a.salida else RESULTADOS / f"escala-{time.strftime('%Y%m%d')}.json"
    previo = None
    if salida.exists():
        try:
            previo = json.loads(salida.read_text(encoding="utf-8"))
            if previo.get("perfil") != a.perfil:
                print(f"{salida} es de otro perfil ({previo.get('perfil')}): usa --salida <otro>.json")
                return 2
        except ValueError:
            previo = None
    op = {"num_ctx": a.num_ctx or None, "think": a.think or None, "usuario_tau2": a.usuario_tau2 or None,
          "permitir_sin_aislamiento": a.permitir_sin_aislamiento, "ollama_url": a.ollama}
    mon = None
    if a.monitor:
        from eval.monitor import Monitor
        mon = Monitor().iniciar()
    try:
        asyncio.run(ejecutar([m for m in a.models.split(",") if m], a.perfil, fabrica=_fabrica_ollama(a.ollama, a.num_ctx, a.temperatura),
                             ids=ids, incluir=incl, opciones=op, salida=salida, previo=previo,
                             preparar_modelo=_preparar_ollama(a.ollama), monitor=mon))
    finally:
        if mon is not None:
            mon.parar()
    print(f"\n{salida}\nMarcador: python -m eval.scorecard {salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
