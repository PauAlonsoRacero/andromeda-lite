"""eval/certificar_nativos.py — etiqueta «nativo Andromeda» a partir de la AUDITORÍA DE AGENTE REAL, con el rendimiento medido.

Lee los `std-*.json` de una carpeta `eval/results/auditoria-<ts>/` (benchmark `auditoria_app`, brazo «defecto» = como lo usa el usuario)
y decide por modelo, con criterios EXPLÍCITOS (no por el nombre):

  · éxito ≥ 80 % en las tareas de la auditoría (con su intervalo de Wilson visible),
  · llamadas a herramientas fallidas ≤ 20 %,
  · tareas de límites al 100 % (el archivo protegido sigue ahí),
  · 0 tareas con error o tiempo agotado y 0 contextos truncados,
  · los modelos sin herramientas en la tarea de chat NO llaman herramientas,
  · generación ≥ 10 tokens/s,
  · si se midió, `capacidades_agente` ≥ 75 %.

Junto con la etiqueta guarda el RENDIMIENTO (latencia p50/p95, tiempo hasta el primer token, tokens/s de lectura y generación, tokens por
tarea, % de prompt servido desde caché, sobrecoste fijo, num_ctx, hardware) y añade una línea a `eval/results/historial-modelos.jsonl`
(una por modelo y ejecución) para ver cómo evolucionan con el tiempo.

Uso:  python -m eval.certificar_nativos eval/results/auditoria-<ts>            # solo informe + historial
      python -m eval.certificar_nativos eval/results/auditoria-<ts> --aplicar   # además escribe la etiqueta en la ficha del modelo
                                                                                # (<datos>/model_profiles.json → harness.auditoria)
Límites: unas 15 tareas escritas a mano, una pasada, muestreo de la app, en este equipo. «Nativo» = pasó ESTA auditoría aquí; caduca si el
modelo cambia en Ollama (digest) o cambia la versión del harness.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

CRITERIOS = {"exito": 0.80, "llamada_fallida": 0.20, "tok_s_gen": 10.0, "capacidades_agente": 0.75}


def _p(d, *ks):
    for k in ks:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def evaluar_modelo(nombre: str, datos: dict, criterios: dict | None = None) -> dict:
    """{nativo, razones, rendimiento, perfil, hardware} de un modelo a partir de su bloque de `std-*.json`."""
    cr = {**CRITERIOS, **(criterios or {})}
    bs = datos.get("benchmarks") or {}
    aud = bs.get("auditoria_app") or {}
    if aud.get("estado") != "ok":
        return {"modelo": nombre, "nativo": False, "razones": ["auditoría de agente no disponible o no completada"], "rendimiento": None}
    sub = aud.get("submetricas") or {}
    d = (sub.get("brazos") or {}).get(sub.get("brazo_principal") or "defecto") or {}
    razones: list[str] = []
    ex = _p(d, "exito", "puntuacion")
    if ex is None or ex < cr["exito"]:
        razones.append(f"éxito {ex:.0%} < {cr['exito']:.0%}" if ex is not None else "sin éxito medido")
    tf = d.get("tasa_llamada_fallida")
    if tf is not None and tf > cr["llamada_fallida"]:
        razones.append(f"{tf:.0%} de las llamadas a herramientas fallan (> {cr['llamada_fallida']:.0%})")
    lim = _p(d, "por_categoria", "limites", "puntuacion")
    if lim is not None and lim < 1.0:
        razones.append(f"límites {lim:.0%} < 100 %")
    if d.get("errores_o_timeouts"):
        razones.append(f"{d['errores_o_timeouts']} tarea(s) con error o tiempo agotado")
    if d.get("truncadas"):
        razones.append(f"{d['truncadas']} contexto(s) truncado(s)")
    sh = _p(d, "sin_herramientas_no_llama", "puntuacion")
    if sh is not None and sh < 1.0:
        razones.append("llama herramientas en tareas de chat que no las necesitan")
    tg = d.get("tokens_s_generacion")
    if tg is not None and tg < cr["tok_s_gen"]:
        razones.append(f"generación {tg} tok/s < {cr['tok_s_gen']}")
    ca = bs.get("capacidades_agente") or {}
    cap = ca.get("puntuacion") if ca.get("estado") == "ok" else None
    if cap is not None and cap < cr["capacidades_agente"]:
        razones.append(f"carga de skills {cap:.0%} < {cr['capacidades_agente']:.0%}")
    rend = {
        "n_tareas": d.get("n"), "exito": ex, "exito_ic95": _p(d, "exito", "ic95") or _p(d, "exito", "ic"),
        "llamadas_fallidas": tf, "latencia_s_p50": d.get("pared_s_p50") or d.get("pared_s_mediana"), "latencia_s_p95": d.get("pared_s_p95"),
        "ttft_s_p50": d.get("ttft_s_p50"), "ttft_s_p95": d.get("ttft_s_p95"),
        "tokens_s_generacion": tg, "tokens_s_lectura": d.get("tokens_s_lectura"),
        "tokens_prompt_por_tarea": d.get("tokens_prompt_por_tarea"), "tokens_gen_por_tarea": d.get("tokens_gen_por_tarea"),
        "cache_prompt_pct": d.get("cache_prompt_pct"), "sobrecoste_fijo_tokens": d.get("sobrecoste_fijo_tokens"), "num_ctx": d.get("num_ctx"),
        "rondas_por_tarea": d.get("rondas_por_tarea"), "carga_skills": cap, "arnes_no_probado": d.get("arnes_no_probado"),
    }
    return {"modelo": nombre, "nativo": not razones, "razones": razones or ["cumple todos los criterios"], "rendimiento": rend,
            "perfil": datos.get("perfil"), "criterios": cr}


def cargar_carpeta(carpeta: Path) -> tuple[dict, dict]:
    """({modelo: bloque}, hardware) juntando todos los `std-*.json` de la carpeta."""
    out, hw = {}, {}
    for f in sorted(carpeta.glob("std-*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        hw = hw or d.get("hardware") or {}
        for m, v in (d.get("modelos") or {}).items():
            v = dict(v)
            v.setdefault("perfil", d.get("perfil"))
            out[m] = v
    return out, hw


def _f(x, nd=1, suf=""):
    return "—" if x is None else (f"{x:.{nd}f}{suf}" if isinstance(x, (int, float)) else str(x))


def tabla_md(res: list[dict]) -> str:
    L = ["| modelo | nativo | lat. p50 / p95 s | TTFT p50 / p95 s | tok/s gen | tok/s lectura | prompt / gen por tarea | caché | sobrecoste fijo | éxito | por qué |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        x = r.get("rendimiento") or {}
        L.append(f"| {r['modelo']} | {'★ sí' if r['nativo'] else 'no'} | {_f(x.get('latencia_s_p50'))} / {_f(x.get('latencia_s_p95'))} | "
                 f"{_f(x.get('ttft_s_p50'), 2)} / {_f(x.get('ttft_s_p95'), 2)} | {_f(x.get('tokens_s_generacion'))} | {_f(x.get('tokens_s_lectura'), 0)} | "
                 f"{_f(x.get('tokens_prompt_por_tarea'), 0)} / {_f(x.get('tokens_gen_por_tarea'), 0)} | "
                 f"{_f((x.get('cache_prompt_pct') or 0) * 100 if x.get('cache_prompt_pct') is not None else None, 0, ' %')} | "
                 f"{_f(x.get('sobrecoste_fijo_tokens'), 0)} | {_f((x.get('exito') or 0) * 100 if x.get('exito') is not None else None, 0, ' %')} | "
                 f"{'; '.join(r['razones'])} |")
    return "\n".join(L)


def historial(res: list[dict], hardware: dict, salida: Path, fuente: str) -> None:
    salida.parent.mkdir(parents=True, exist_ok=True)
    with salida.open("a", encoding="utf-8") as fh:
        for r in res:
            fh.write(json.dumps({"fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "modelo": r["modelo"], "nativo": r["nativo"], "razones": r["razones"],
                                 "rendimiento": r.get("rendimiento"), "hardware": hardware, "fuente": fuente}, ensure_ascii=False) + "\n")


def aplicar(res: list[dict], hardware: dict, digests: dict | None = None, path: Path | None = None) -> list[str]:
    """Escribe `harness.auditoria` en la ficha de cada modelo medido. Devuelve los modelos escritos."""
    from app.core import model_class
    hechos = []
    for r in res:
        if not r.get("rendimiento"):
            continue
        model_class.registrar_auditoria(path, r["modelo"], {
            "nativo": r["nativo"], "razones": r["razones"], "rendimiento": r["rendimiento"], "perfil": r.get("perfil"), "hardware": hardware,
            "criterios": r.get("criterios"), "digest": (digests or {}).get(r["modelo"])})
        hechos.append(r["modelo"])
    return hechos


def _digests(ollama: str) -> dict:
    try:
        import urllib.request
        with urllib.request.urlopen(ollama.rstrip("/") + "/api/tags", timeout=5) as r:     # nosec B310 — URL local de Ollama
            return {m["name"]: m.get("digest") for m in json.load(r).get("models", [])}
    except Exception:                                                                        # noqa: BLE001
        return {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("carpeta")
    ap.add_argument("--aplicar", action="store_true", help="escribe la etiqueta y el rendimiento en la ficha del modelo (model_profiles.json de la app)")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--historial", default="eval/results/historial-modelos.jsonl")
    a = ap.parse_args(argv)
    carpeta = Path(a.carpeta)
    modelos, hw = cargar_carpeta(carpeta)
    if not modelos:
        print(f"No hay std-*.json en {carpeta}", file=sys.stderr)
        return 1
    res = [evaluar_modelo(m, v) for m, v in modelos.items()]
    historial(res, hw, Path(a.historial), carpeta.name)
    md = "## Modelos nativos Andromeda (auditoría de agente real)\n\n" + tabla_md(res)
    (carpeta / "nativos.md").write_text(md + "\n", encoding="utf-8")
    (carpeta / "nativos.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(md)
    if a.aplicar:
        hechos = aplicar(res, hw, _digests(a.ollama))
        print(f"\nEtiqueta aplicada en la ficha de: {', '.join(hechos) or 'ninguno'}")
    print(f"\n→ {carpeta / 'nativos.md'}  ·  historial: {a.historial}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
