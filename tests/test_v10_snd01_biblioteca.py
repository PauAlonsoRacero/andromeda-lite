"""SND-01 — biblioteca de audio original: manifiesto completo, cada archivo existe y decodifica, sin recortes y con
licencia documentada; reproducible desde el script."""
import importlib.util
import json
import struct
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SND = ROOT / "frontend/public/sounds"
MAN = json.loads((SND / "manifest.json").read_text(encoding="utf-8"))
BRIEF = {"welcome_score", "ready", "close", "approval_needed", "plan_ready", "task_done", "error", "warning", "success",
         "record_start", "record_stop", "emergency", "update_available", "send", "copy", "new_item", "delete", "pin",
         "palette", "panel_open", "incognito_on", "incognito_off", "bell"}


def test_manifiesto_cubre_el_brief_con_todos_los_campos():
    ids = {s["id"] for s in MAN["sounds"]}
    assert BRIEF <= ids
    for s in MAN["sounds"]:
        for k in ("id", "file", "duration_ms", "category", "tier", "level", "license", "origin", "version", "sync_points_s", "variants"):
            assert k in s, (s["id"], k)
        assert s["license"].startswith("MIT") and "terceros" in s["license"]
        assert s["tier"] in ("T1", "T2", "T3") and s["level"] in ("essentials", "complete")


def test_cada_archivo_existe_decodifica_y_no_recorta():
    for s in MAN["sounds"]:
        with wave.open(str(SND / s["file"]), "rb") as w:
            assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == MAN["format"]["sample_rate"]
            n = w.getnframes()
            assert abs(n * 1000 / w.getframerate() - s["duration_ms"]) <= 1
            datos = struct.unpack(f"<{n}h", w.readframes(n))
        pico = max(abs(v) for v in datos)
        assert pico < 32767, f"{s['id']}: recorta"
        assert abs(datos[-1]) < 200, f"{s['id']}: chasquido al final"


def test_nivel_por_categoria_t1_mas_presente_que_t3():
    pk = {t: v["peak_dbfs"] for t, v in MAN["tiers"].items()}
    assert pk["T1"] > pk["T2"] > pk["T3"]
    for s in MAN["sounds"]:
        assert abs(s["peak_dbfs"] - pk[s["tier"]]) < 0.2, s["id"]


def test_duraciones_del_brief():
    tope = {"send": 100, "copy": 100, "pin": 120, "palette": 120, "panel_open": 120, "record_start": 200, "record_stop": 200,
            "error": 400, "warning": 400, "success": 400, "ready": 600, "close": 600, "task_done": 600}
    for s in MAN["sounds"]:
        if s["id"] in tope:
            assert s["duration_ms"] <= tope[s["id"]], s["id"]


def test_bienvenida_definitiva_con_marcas_del_storyboard():
    """SND-02: ya no es provisional; 6–7 s (maestro) y las marcas en orden creciente dentro de la duración."""
    w = next(s for s in MAN["sounds"] if s["id"] == "welcome_score")
    assert w["provisional"] is False and list(w["sync_points_s"]) == ["aparicion", "formacion", "identidad", "saludos", "entrada"]
    t = list(w["sync_points_s"].values())
    assert t == sorted(t) and 6000 <= w["duration_ms"] <= 7000 and t[-1] * 1000 < w["duration_ms"]


def test_reproducible_desde_el_script():
    spec = importlib.util.spec_from_file_location("make_sounds", ROOT / "scripts/design/make_sounds.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.main(["--check"]) == 0
