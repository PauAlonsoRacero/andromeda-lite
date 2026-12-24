"""QA-07 · recursos audiovisuales: auditoría automática de los WAV del manifiesto (existen, decodifican, duración y licencia,
silencio, niveles, simultaneidad) y la primera ejecución una vez / dos arranques seguidos. La escucha en macOS y Windows
empaquetados es manual (docs/dev/qa07-audio-verificacion-manual.md)."""
import importlib.util
import json
import shutil
import struct
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa07_audio_audit as qa  # noqa: E402

MAN = json.loads((qa.SND / "manifest.json").read_text(encoding="utf-8"))


def _copia(tmp_path):
    d = tmp_path / "sounds"
    shutil.copytree(qa.SND, d)
    return d, json.loads((d / "manifest.json").read_text(encoding="utf-8"))


def _escribe(path, muestras, sr=32000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes(struct.pack(f"<{len(muestras)}h", *muestras))


def test_el_manifiesto_real_pasa_la_auditoria():
    r = qa.analizar(MAN)
    assert r["fallos"] == [], r["fallos"]
    assert len(r["sonidos"]) == len(MAN["sounds"])


def test_niveles_medidos_decrecen_por_escalon():
    med = qa.analizar(MAN)["rms_mediana_por_escalon"]
    assert med["T1"] > med["T2"] > med["T3"]


def test_la_auditoria_detecta_silencio_duracion_y_licencia(tmp_path):
    d, man = _copia(tmp_path)
    a, b, c = man["sounds"][1], man["sounds"][2], man["sounds"][3]
    _escribe(d / a["file"], [0] * 3200)                                          # mudo
    a["duration_ms"] = 100
    b["duration_ms"] += 50                                                       # duración declarada ≠ real
    c["license"] = ""                                                            # licencia sin declarar
    fallos = " | ".join(qa.analizar(man, d)["fallos"])
    assert f"{a['id']}: archivo mudo" in fallos
    assert f"{b['id']}: duración" in fallos and f"{c['id']}: falta license" in fallos


def test_la_auditoria_detecta_recorte_chasquido_y_archivo_ausente(tmp_path):
    d, man = _copia(tmp_path)
    a, b = man["sounds"][1], man["sounds"][2]
    n = int(a["duration_ms"] * 32)
    _escribe(d / a["file"], [-32768] * n)
    (d / b["file"]).unlink()
    fallos = " | ".join(qa.analizar(man, d)["fallos"])
    assert f"{a['id']}: recorta" in fallos and f"{a['id']}: chasquido" in fallos and f"{b['id']}: falta" in fallos


def test_silencio_inicial_largo_se_marca(tmp_path):
    d, man = _copia(tmp_path)
    s = man["sounds"][1]
    n = int(s["duration_ms"] * 32)
    _escribe(d / s["file"], [0] * (n // 2) + [int(20000 * ((i % 40) / 40 - .5)) for i in range(n - n // 2 - 1)] + [0])
    assert any("silencio inicial" in f for f in qa.analizar(man, d)["fallos"])


def test_simultaneidad_el_peor_solape_sin_limitar_recorta_y_el_maestro_lo_limita():
    pm = qa.analizar(MAN)["mezcla_peor_caso"]
    assert pm["pico_maestro_lineal"] > 1.0, "si esto deja de recortar, el limitador sería innecesario: revisa el supuesto"
    assert pm["limitador_en_maestro"] is True
    src = (ROOT / "frontend/src/services/sound.js").read_text(encoding="utf-8")
    assert "MAX_VOICES = 3" in src and f"MAX_VOICES = {qa.MAX_VOICES}" in src and f"MIN_GAP_MS = {qa.MIN_GAP_MS}" in src


def test_sin_limitador_la_auditoria_falla(tmp_path, monkeypatch):
    real = Path.read_text

    def fake(self, *a, **k):
        t = real(self, *a, **k)
        return t.replace("createDynamicsCompressor", "x") if self.name == "sound.js" else t
    monkeypatch.setattr(Path, "read_text", fake)
    assert any("limitador" in f for f in qa.analizar(MAN)["fallos"])


# ── Primera ejecución: la Bienvenida (y su música) suena una vez, también con dos arranques seguidos ─────────────────────
_spec = importlib.util.spec_from_file_location("fr_qa07", ROOT / "backend/app/core/first_run.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)


def test_primera_ejecucion_una_vez_y_en_dos_arranques_seguidos(tmp_path):
    muestra = []
    for _ in range(3):                                                           # tres arranques consecutivos
        d = fr.decide(tmp_path, env={})
        muestra.append(d["show"])
        if d["show"]:
            fr.mark_started(tmp_path)
            fr.mark_seen(tmp_path)
    assert muestra == [True, False, False]


def test_dos_arranques_seguidos_sin_terminar_la_repiten_y_terminada_no(tmp_path):
    assert fr.decide(tmp_path, env={})["show"] is True
    fr.mark_started(tmp_path)                                                    # se cerró a mitad
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "not_finished"}
    fr.mark_started(tmp_path)
    fr.mark_seen(tmp_path, skipped=True)
    assert fr.decide(tmp_path, env={})["show"] is False and fr.decide(tmp_path, env={})["show"] is False


def test_la_musica_de_bienvenida_solo_la_reproduce_la_escena_de_arranque():
    uso = []
    for p in list((ROOT / "frontend/src").rglob("*.js*")) + [ROOT / "desktop.py"] + list((ROOT / "backend/app").rglob("*.py")):
        if "welcome_score" in p.read_text(encoding="utf-8", errors="ignore"):
            uso.append(p.relative_to(ROOT).as_posix())
    assert uso == ["desktop.py"], uso


def test_hay_lista_manual_para_macos_y_windows_empaquetados():
    t = (ROOT / "docs/dev/qa07-audio-verificacion-manual.md").read_text(encoding="utf-8")
    assert "macOS" in t and "Windows" in t and "WKWebView" in t and "WebView2" in t
    assert t.count("- [ ]") >= 12
