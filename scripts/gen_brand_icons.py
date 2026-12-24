#!/usr/bin/env python3
"""UI-01: genera frontend/src/data/brands.json con los logos de conectores y CLI, EMPAQUETADOS en local.

Fuente: paquete npm `simple-icons` (CC0-1.0). Se ejecuta a mano al cambiar el catálogo, no en el build:
    npm i --prefix /tmp/si simple-icons && python scripts/gen_brand_icons.py /tmp/si/node_modules/simple-icons
El resultado (solo la ruta `d` del trazado y el color de marca) va al repositorio, de modo que la aplicación
nunca descarga un logo de la red. Las marcas sin logo en la fuente (AWS, Azure, Monday…) quedan sin entrada y la
interfaz dibuja un monograma. Las marcas son de sus propietarios: ver docs/BRANDS.md.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "frontend" / "src" / "data" / "brands.json"

# id del conector MCP o perfil CLI → slug de simple-icons
SLUGS = {
    "git": "git", "pandoc": "pandoc", "notion": "notion", "notion-remote": "notion", "linear": "linear",
    "figma": "figma", "figma-remote": "figma", "obsidian": "obsidian", "gmail": "gmail",
    "google-calendar": "googlecalendar", "atlassian": "atlassian", "asana": "asana", "github": "github",
    "sentry": "sentry", "vercel": "vercel", "supabase": "supabase", "cloudflare-docs": "cloudflare",
    "huggingface": "huggingface", "webflow": "webflow", "stripe": "stripe", "paypal": "paypal",
    "square": "square", "intercom": "intercom", "brave-search": "brave",
    # perfiles CLI
    "docker": "docker", "gcloud": "googlecloud", "gh": "github", "kubectl": "kubernetes", "ollama": "ollama",
}


def main(src: str) -> int:
    base = Path(src)
    pkg = json.loads((base / "package.json").read_text(encoding="utf-8"))
    hexes = {}
    data_js = base / "data" / "simple-icons.json"
    if data_js.exists():
        for e in json.loads(data_js.read_text(encoding="utf-8")):
            slug = e.get("slug") or re.sub(r"[^a-z0-9]", "", e["title"].lower())
            hexes[slug] = e.get("hex", "")
    icons, missing = {}, []
    for bid, slug in sorted(SLUGS.items()):
        f = base / "icons" / f"{slug}.svg"
        if not f.exists():
            missing.append(bid)
            continue
        m = re.search(r'<path d="([^"]+)"', f.read_text(encoding="utf-8"))
        if not m:
            missing.append(bid)
            continue
        icons[bid] = {"d": m.group(1), "hex": hexes.get(slug, "")}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": f"simple-icons {pkg['version']} (CC0-1.0)", "viewBox": "0 0 24 24",
                               "icons": icons}, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(icons)} logos escritos en {OUT.relative_to(ROOT)}; sin logo (monograma): {', '.join(missing) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/si/node_modules/simple-icons"))
