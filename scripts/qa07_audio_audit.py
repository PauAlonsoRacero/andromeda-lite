#!/usr/bin/env python3
"""qa07_audio_audit.py — QA-07: auditoría AUTOMÁTICA de los recursos de audio (sin depender del oído humano).

Comprueba, leyendo los WAV reales y el manifiesto:
  · cada archivo existe, decodifica (PCM 16 bits mono, frecuencia del manifiesto) y su duración coincide con la declarada;
  · licencia, autor y origen declarados (nada de terceros sin declarar);
  · silencio: ningún archivo está mudo, el arranque/final no es silencio largo y el final no deja chasquidos;
  · niveles: el pico y el RMS medidos respetan el escalón del manifiesto (T1 > T2 > T3) con tolerancia;
  · simultaneidad: el peor caso que admite el motor (MAX_VOICES a la vez) mezclado en fase no recorta el maestro.
Uso:  scripts/qa07_audio_audit.py [--json ruta]   → código 1 si algo falla. La escucha en el producto empaquetado es
manual: docs/dev/qa07-audio-verificacion-manual.md.
"""
from __future__ import annotations

import json
import itertools
import math
import struct
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SND = ROOT / "frontend/public/sounds"
TOL_DB = 0.3                      # tolerancia entre el pico medido y el declarado por escalón
SILENCIO = 1e-3                   # amplitud normalizada por debajo de la cual se considera silencio (≈ -60 dBFS)
MAX_SILENCIO_INICIAL_MS = 120     # un sonido de interfaz no puede empezar con silencio perceptible
MAX_SILENCIO_FINAL_MS = 1500      # la cola de reverberación puede ser larga, pero no arbitraria
CHASQUIDO = 200 / 32768           # amplitud de la última muestra admitida
MIN_GAP_MS = 120                  # idem (hueco mínimo entre sonidos)
MAX_VOICES = 3                    # debe coincidir con frontend/src/services/sound.js (la prueba lo verifica)


def _leer(path: Path):
    with wave.open(str(path), "rb") as w:
        n, sr = w.getnframes(), w.getframerate()
        fmt = (w.getnchannels(), w.getsampwidth(), sr)
        datos = [v / 32768 for v in struct.unpack(f"<{n}h", w.readframes(n))]
    return fmt, datos


def _db(x: float) -> float:
    return 20 * math.log10(x) if x > 0 else -math.inf


def analizar(man: dict, base: Path = SND) -> dict:
    """{"sonidos": {id: {...medidas}}, "fallos": [str], "mezcla_peor_caso": {...}}"""
    fallos: list[str] = []
    fmt_man = man.get("format", {})
    tiers = {k: v["peak_dbfs"] for k, v in man.get("tiers", {}).items()}
    medidas: dict[str, dict] = {}
    señales: dict[str, tuple[int, list[float]]] = {}
    for s in man.get("sounds", []):
        sid, f = s["id"], base / s["file"]
        if not f.is_file():
            fallos.append(f"{sid}: falta {s['file']}")
            continue
        try:
            (ch, sw, sr), x = _leer(f)
        except (wave.Error, struct.error, EOFError) as exc:
            fallos.append(f"{sid}: no decodifica ({exc})")
            continue
        if (ch, sw, sr) != (fmt_man.get("channels"), 2, fmt_man.get("sample_rate")):
            fallos.append(f"{sid}: formato {ch}ch/{sw * 8}bit/{sr}Hz distinto del manifiesto")
        dur_ms = len(x) * 1000 / sr
        if abs(dur_ms - s.get("duration_ms", -1)) > 1:
            fallos.append(f"{sid}: duración {dur_ms:.0f} ms ≠ declarada {s.get('duration_ms')} ms")
        for k in ("license", "author", "origin"):
            if not str(s.get(k, "")).strip():
                fallos.append(f"{sid}: falta {k} en el manifiesto")
        pico = max((abs(v) for v in x), default=0.0)
        rms = math.sqrt(sum(v * v for v in x) / len(x)) if x else 0.0
        ini = next((i for i, v in enumerate(x) if abs(v) > SILENCIO), len(x))
        fin = next((i for i, v in enumerate(reversed(x)) if abs(v) > SILENCIO), len(x))
        m = {"duracion_ms": round(dur_ms, 1), "pico_dbfs": round(_db(pico), 2), "rms_dbfs": round(_db(rms), 2),
             "silencio_inicial_ms": round(ini * 1000 / sr, 1), "silencio_final_ms": round(fin * 1000 / sr, 1), "tier": s.get("tier")}
        medidas[sid] = m
        if pico <= SILENCIO or ini >= len(x):
            fallos.append(f"{sid}: archivo mudo")
            continue
        if pico >= 1.0:
            fallos.append(f"{sid}: recorta")
        if m["silencio_inicial_ms"] > MAX_SILENCIO_INICIAL_MS:
            fallos.append(f"{sid}: {m['silencio_inicial_ms']} ms de silencio inicial")
        if m["silencio_final_ms"] > MAX_SILENCIO_FINAL_MS:
            fallos.append(f"{sid}: {m['silencio_final_ms']} ms de silencio final")
        if abs(x[-1]) > CHASQUIDO:
            fallos.append(f"{sid}: chasquido al final")
        esperado = tiers.get(s.get("tier"))
        if esperado is not None and abs(m["pico_dbfs"] - esperado) > TOL_DB:
            fallos.append(f"{sid}: pico {m['pico_dbfs']} dBFS fuera del escalón {s.get('tier')} ({esperado} dBFS)")
        señales[sid] = (sr, x)
    # escalones ordenados por nivel medido: la mediana T1 > T2 > T3 (RMS)
    med = {t: sorted(v["rms_dbfs"] for v in medidas.values() if v["tier"] == t) for t in tiers}
    med = {t: l[len(l) // 2] for t, l in med.items() if l}
    if all(t in med for t in ("T1", "T2", "T3")) and not (med["T1"] > med["T2"] > med["T3"]):
        fallos.append(f"niveles: mediana RMS no decrece T1>T2>T3 ({med})")
    peor = _peor_mezcla(señales, medidas)
    limitador = "createDynamicsCompressor" in (ROOT / "frontend/src/services/sound.js").read_text(encoding="utf-8")
    peor["limitador_en_maestro"] = limitador
    if peor["pico_maestro_lineal"] > 1.0 and not limitador:
        fallos.append(f"simultaneidad: {'+'.join(peor['sonidos'])} suman {peor['pico_maestro_dbfs']} dBFS y el maestro no tiene limitador")
    return {"sonidos": medidas, "fallos": fallos, "mezcla_peor_caso": peor, "rms_mediana_por_escalon": med}


def _peor_mezcla(señales: dict, medidas: dict) -> dict:
    """Peor solape que admite el motor: MAX_VOICES sonidos (los de mayor pico entre los de menos de 1,5 s) lanzados con el
    hueco mínimo entre sonidos (MIN_GAP_MS) y volumen máximo (ganancia del maestro 0.9). Mide el pico SIN limitar."""
    cand = [i for i in sorted(señales, key=lambda i: -medidas[i]["pico_dbfs"]) if medidas[i]["duracion_ms"] <= 1500 and i != "welcome_score"][:6]
    mejor: tuple[float, tuple] = (0.0, ())
    for tri in itertools.permutations(cand, min(MAX_VOICES, len(cand))):
        sr = señales[tri[0]][0]
        n = max(len(señales[i][1]) + k * MIN_GAP_MS * sr // 1000 for k, i in enumerate(tri))
        mezcla = [0.0] * n
        for k, i in enumerate(tri):
            o = k * MIN_GAP_MS * sr // 1000
            for j, v in enumerate(señales[i][1]):
                mezcla[o + j] += v
        pico = max(abs(v) for v in mezcla)
        if pico > mejor[0]:
            mejor = (pico, tri)
    p = mejor[0] * 0.9
    return {"sonidos": list(mejor[1]), "pico_maestro_lineal": round(p, 4), "pico_maestro_dbfs": round(_db(p), 2)}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    man = json.loads((SND / "manifest.json").read_text(encoding="utf-8"))
    r = analizar(man)
    if "--json" in argv:
        Path(argv[argv.index("--json") + 1]).write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
    for f in r["fallos"]:
        print("FALLA", f)
    pm = r["mezcla_peor_caso"]
    print(f"{len(r['sonidos'])} sonidos · peor solape de {MAX_VOICES} ({'+'.join(pm['sonidos'])}): {pm['pico_maestro_dbfs']} dBFS antes del "
          f"limitador ({'con' if pm['limitador_en_maestro'] else 'SIN'} limitador) · fallos: {len(r['fallos'])}")
    return 1 if r["fallos"] else 0


if __name__ == "__main__":
    sys.exit(main())
