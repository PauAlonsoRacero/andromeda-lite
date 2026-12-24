#!/usr/bin/env python3
"""SND-01 — biblioteca de audio ORIGINAL de Andromeda, generada por este script (sin muestras ni sonidos de terceros).

Dirección (Apéndice B.2): campanas de cristal suaves, pads cálidos, reverberación larga y discreta y un motivo de tres
notas con intervalos abiertos (quintas: La4 · Mi5 · Si5) como firma. Síntesis aditiva en Python puro: la misma entrada
da siempre los mismos archivos (reproducible y auditable). Licencia: la del proyecto (MIT), autoría «Andromeda».

  scripts/design/make_sounds.py            → escribe frontend/public/sounds/*.wav y manifest.json
  scripts/design/make_sounds.py --check    → regenera en memoria y falla si los archivos del repo no coinciden

Máster y distribución: WAV PCM 16 bits mono a 32 kHz. Es sin pérdida y lo decodifican WKWebView (Safari) y WebView2
(Chromium) sin códecs extra; las piezas son cortas, así que el peso es bajo. Pendiente de prueba en las apps nativas.
"""
from __future__ import annotations

import io
import json
import math
import struct
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/public/sounds"
SR = 32000
LICENSE = "MIT (proyecto Andromeda); obra original generada por scripts/design/make_sounds.py, sin muestras de terceros"

# Nivel por categoría: T1 (atención, resultado) más presente; T3 (micro, contexto) más discreto. Pico en dBFS.
TIER_PEAK = {"T1": -3.0, "T2": -6.0, "T3": -12.0}
A4, E5, B5, FS6 = 440.0, 659.255, 987.767, 1479.978


def note(f, dur, *, t0=0.0, gain=1.0, attack=0.006, partials=((1, 1.0), (2.0, .22), (2.76, .10), (5.40, .03)), decay=None):
    """Campana de cristal: parciales inarmónicos con caída exponencial (los agudos caen antes)."""
    decay = decay or dur
    return ("bell", f, dur, t0, gain, attack, partials, decay)


def pad(freqs, dur, *, t0=0.0, gain=1.0, attack=0.8, release=1.2):
    return ("pad", freqs, dur, t0, gain, attack, release)


def render(events, length, reverb=0.18):
    n = int(length * SR)
    buf = [0.0] * n
    for ev in events:
        if ev[0] == "bell":
            _, f, dur, t0, gain, attack, partials, decay = ev
            s0, s1 = int(t0 * SR), min(n, int((t0 + dur) * SR))
            for mult, g in partials:
                fr = f * mult
                if fr > SR / 2.2:
                    continue
                tau = decay / (2.6 + mult)             # los parciales altos se apagan antes
                w = 2 * math.pi * fr / SR
                for i in range(s0, s1):
                    t = (i - s0) / SR
                    env = min(1.0, t / attack) * math.exp(-t / tau)
                    buf[i] += gain * g * env * math.sin(w * (i - s0))
        else:
            _, freqs, dur, t0, gain, attack, release = ev
            s0, s1 = int(t0 * SR), min(n, int((t0 + dur) * SR))
            for k, f in enumerate(freqs):
                for det in (-0.0025, 0.0025):        # dos voces ligeramente desafinadas: calidez
                    w = 2 * math.pi * f * (1 + det) / SR
                    for i in range(s0, s1):
                        t = (i - s0) / SR
                        env = min(1.0, t / attack) * min(1.0, max(0.0, (dur - t) / release))
                        buf[i] += gain * 0.5 * env * math.sin(w * (i - s0) + k)
    if reverb > 0:
        buf = _reverb(buf, reverb)
    # fundido final de 12 ms: sin chasquidos
    fade = int(0.012 * SR)
    for i in range(fade):
        buf[n - 1 - i] *= i / fade
    return buf


def _reverb(x, wet):
    """Schroeder: 4 peines en paralelo + 2 pasatodo. Discreta y larga."""
    def comb(sig, d, fb):
        out, b = [0.0] * len(sig), [0.0] * d
        j = 0
        for i, s in enumerate(sig):
            y = b[j]
            b[j] = s + y * fb
            out[i] = y
            j = (j + 1) % d
        return out

    def allpass(sig, d, g):
        out, b = [0.0] * len(sig), [0.0] * d
        j = 0
        for i, s in enumerate(sig):
            y = b[j]
            v = s + y * g
            b[j] = v
            out[i] = y - g * v
            j = (j + 1) % d
        return out
    c = [comb(x, int(SR * ms / 1000), fb) for ms, fb in ((29.7, .78), (37.1, .76), (41.1, .74), (43.7, .72))]
    s = [sum(v) / 4 for v in zip(*c, strict=True)]
    s = allpass(allpass(s, int(SR * .005), .7), int(SR * .0017), .7)
    return [d + wet * r for d, r in zip(x, s, strict=True)]


def normalize(buf, peak_db):
    pk = max(1e-9, max(abs(v) for v in buf))
    k = (10 ** (peak_db / 20)) / pk
    return [v * k for v in buf]


def wav_bytes(buf) -> bytes:
    bio = io.BytesIO()
    with wave.open(bio, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", max(-32767, min(32767, int(round(v * 32767))))) for v in buf))
    return bio.getvalue()


def stats(buf):
    pk = max(abs(v) for v in buf)
    rms = math.sqrt(sum(v * v for v in buf) / len(buf))
    return round(20 * math.log10(max(pk, 1e-9)), 2), round(20 * math.log10(max(rms, 1e-9)), 2)


# ── La biblioteca (Apéndice B.2) ─────────────────────────────────────────────────────────────────────────────────────
def _motif(t=0.0, g=1.0, dur=0.9):
    return [note(A4, dur, t0=t, gain=g), note(E5, dur, t0=t + .09, gain=g * .9), note(B5, dur * 1.2, t0=t + .18, gain=g * .8)]


def library():
    L = {}

    def add(id_, cat, tier, level, length, events, reverb=0.18, **extra):
        L[id_] = dict(category=cat, tier=tier, level=level, length=length, events=events, reverb=reverb, **extra)

    # Bienvenida · SND-02 (definitiva, 15-nov): compuesta sobre el storyboard aprobado de BOOT-01 (6,8 s, 6 saludos).
    # Pad grave sin golpe → pad que asciende → motivo de marca en quintas → silencio relativo bajo los saludos →
    # acorde de La mayor que resuelve en la entrada (no hay otro sonido de «app lista»).
    sync = {"aparicion": 0.0, "formacion": 1.1, "identidad": 2.4, "saludos": 3.3, "entrada": 5.4}
    add("welcome_score", "marca", "T2", "essentials", 6.8,
        [pad([110.0, 164.81], 6.0, t0=0, gain=.55, attack=1.3, release=1.5),
         pad([220.0, 329.63], 1.6, t0=1.1, gain=.30, attack=.8, release=.7),
         pad([246.94, 369.99], 1.2, t0=1.7, gain=.22, attack=.6, release=.6)]
        + _motif(t=2.4, g=.8, dur=1.5)
        + [note(E5 * 2, .9, t0=3.6, gain=.12), note(B5 * 2, .9, t0=4.5, gain=.10),
           pad([220.0, 277.18, 329.63], 1.5, t0=5.2, gain=.34, attack=.22, release=1.1),
           note(A4 * 2, 1.0, t0=5.4, gain=.28)],
        reverb=.28, sync=sync)
    add("ready", "marca", "T2", "complete", .6, _motif(dur=.45, g=.7))
    add("close", "marca", "T2", "complete", .6, [note(B5, .42, gain=.7), note(E5, .42, t0=.08, gain=.75), note(A4, .5, t0=.16, gain=.8)])
    add("approval_needed", "atencion", "T1", "essentials", .5, [note(E5, .3, gain=.9), note(E5, .3, t0=.18, gain=.7)])
    add("plan_ready", "atencion", "T1", "essentials", .5, [note(E5, .32, gain=.8), note(B5, .32, t0=.12, gain=.7)])
    add("task_done", "resultado", "T1", "essentials", .6, [note(E5, .4, gain=.8), note(A4 * 2, .5, t0=.1, gain=.75)])
    add("error", "resultado", "T1", "essentials", .4, [note(311.13, .3, gain=.9, partials=((1, 1.0), (2.0, .12))), note(277.18, .3, t0=.13, gain=.8, partials=((1, 1.0), (2.0, .12)))], reverb=.1)
    add("warning", "resultado", "T1", "essentials", .4, [note(587.33, .2, gain=.8), note(587.33, .2, t0=.17, gain=.7)], reverb=.1)
    add("success", "resultado", "T1", "essentials", .4, [note(B5, .25, gain=.7), note(FS6, .3, t0=.08, gain=.6)])
    add("record_start", "funcion", "T2", "essentials", .2, [note(E5, .15, gain=.7), note(B5, .12, t0=.05, gain=.5)], reverb=.05)
    add("record_stop", "funcion", "T2", "essentials", .2, [note(B5, .15, gain=.6), note(E5, .12, t0=.05, gain=.6)], reverb=.05)
    add("emergency", "atencion", "T1", "essentials", .5, [note(233.08, .45, gain=1.0, partials=((1, 1.0), (2.0, .3), (3.0, .1))), note(220.0, .4, t0=.05, gain=.6)], reverb=.08)
    add("update_available", "atencion", "T1", "essentials", .5, [note(A4 * 2, .35, gain=.7), note(E5 * 2, .35, t0=.1, gain=.55)])
    add("send", "micro", "T3", "complete", .1, [note(1318.5, .08, gain=.6, partials=((1, 1.0), (2.0, .1)))], reverb=0)
    add("copy", "micro", "T3", "complete", .1, [note(1760.0, .07, gain=.5, partials=((1, 1.0),))], reverb=0)
    add("new_item", "confirmacion", "T2", "complete", .2, [note(E5, .14, gain=.6), note(B5, .14, t0=.05, gain=.5)], reverb=.06)
    add("delete", "confirmacion", "T2", "complete", .25, [note(392.0, .2, gain=.6, partials=((1, 1.0), (2.0, .08))), note(293.66, .16, t0=.06, gain=.5, partials=((1, 1.0),))], reverb=.05)
    add("pin", "micro", "T3", "complete", .12, [note(B5 * 2, .1, gain=.5)], reverb=0)
    add("palette", "micro", "T3", "complete", .12, [note(E5 * 2, .1, gain=.5)], reverb=0)
    add("panel_open", "micro", "T3", "complete", .12, [note(A4 * 2, .1, gain=.5)], reverb=0)
    add("incognito_on", "contexto", "T3", "complete", .5, [pad([220.0, 329.63], .5, gain=.6, attack=.12, release=.3)], reverb=.15)
    add("incognito_off", "contexto", "T3", "complete", .5, [pad([329.63, 493.88], .5, gain=.6, attack=.12, release=.3)], reverb=.15)
    add("bell", "micro", "T3", "complete", .3, [note(B5, .28, gain=.6)], reverb=.05)
    return L


def build():
    files, manifest = {}, {"version": 1, "format": {"container": "wav", "codec": "pcm_s16le", "channels": 1, "sample_rate": SR},
                           "generator": "scripts/design/make_sounds.py", "license_default": LICENSE,
                           "levels": {"essentials": "Esenciales", "complete": "Completo"},
                           "tiers": {k: {"peak_dbfs": v} for k, v in TIER_PEAK.items()}, "sounds": []}
    for id_, d in library().items():
        buf = normalize(render(d["events"], d["length"], d["reverb"]), TIER_PEAK[d["tier"]])
        data = wav_bytes(buf)
        pk, rms = stats(buf)
        files[f"{id_}.wav"] = data
        manifest["sounds"].append({"id": id_, "file": f"{id_}.wav", "duration_ms": round(len(buf) * 1000 / SR), "category": d["category"],
                                   "tier": d["tier"], "level": d["level"], "license": LICENSE, "author": "Andromeda",
                                   "origin": "síntesis aditiva original (campana de cristal / pad) + reverberación Schroeder",
                                   "version": 1, "sync_points_s": d.get("sync", {}), "variants": [],
                                   "provisional": bool(d.get("provisional")), "peak_dbfs": pk, "rms_dbfs": rms})
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=1) + "\n").encode()
    return files


def main(argv):
    files = build()
    if "--check" in argv:
        malos = [n for n, b in files.items() if not (OUT / n).exists() or (OUT / n).read_bytes() != b]
        for n in malos:
            print("desfasado:", n)
        return 1 if malos else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for n, b in files.items():
        (OUT / n).write_bytes(b)
    print(f"{len(files) - 1} sonidos + manifest.json en {OUT.relative_to(ROOT)} ({sum(len(b) for b in files.values()) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
