#!/usr/bin/env python3
"""BOOT-01 · fase de diseño: genera el animatic autónomo de la Bienvenida (HTML con logo y música provisional embebidos,
sin red) (aprobado el 15-nov; la producción es desktop_assets/welcome_scene.html). Salida: docs/dev/boot01-animatic.html"""
import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TPL = Path(__file__).resolve().parent / "boot01_animatic_template.html"


def main() -> int:
    man = json.loads((ROOT / "frontend/public/sounds/manifest.json").read_text(encoding="utf-8"))
    w = next(s for s in man["sounds"] if s["id"] == "welcome_score")
    logo = base64.b64encode((ROOT / "frontend/public/andromeda-logo.png").read_bytes()).decode()
    audio = base64.b64encode((ROOT / "frontend/public/sounds" / w["file"]).read_bytes()).decode()
    html = (TPL.read_text(encoding="utf-8").replace("__LOGO__", "data:image/png;base64," + logo)
            .replace("__AUDIO__", "data:audio/wav;base64," + audio).replace("__SYNC__", json.dumps(w["sync_points_s"])).replace("__END__", str(round(w["duration_ms"] / 1000, 3))))
    out = ROOT / "docs/dev/boot01-animatic.html"
    out.write_text(html, encoding="utf-8")
    print(f"{out.relative_to(ROOT)} ({out.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
