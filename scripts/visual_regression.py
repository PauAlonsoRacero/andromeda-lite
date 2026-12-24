#!/usr/bin/env python3
"""visual_regression.py — QA-05: regresión visual de la app real (diseños 1.0/1.1/1.2 × claro/oscuro × incógnito).

Reglas (plan v10, QA-05):
  · animaciones congeladas (reduced-motion + CSS que anula animation/transition + caret oculto) y viewport/escala fijos;
  · la línea base es EXPLÍCITA: vive en tests/visual/app/<plataforma>/<combo>/<pantalla>.png y solo se escribe con
    `--update-baselines`; nunca se crea sola. Sin línea base para la plataforma → estado «sin_base» (no es «pasa»);
  · la línea base es por plataforma (tipografías y suavizado cambian entre equipos): no se compara entre plataformas;
  · informe de diferencias (JSON + Markdown) con el ratio por captura y, para las que fallan, una imagen de diferencia.

Uso:
  python scripts/visual_regression.py compare <captura_dir> [--tol 0.002] [--report out_dir]
  python scripts/visual_regression.py capture <puerto> <captura_dir>          (con la app levantada; ver tests/e2e/visual_flow.py)
  python scripts/visual_regression.py update-baselines <captura_dir>          (explícito: copia las capturas como nueva base)
"""
from __future__ import annotations

import json
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_ROOT = ROOT / "tests/visual/app"
TOL_DEFAULT = 0.002            # fracción media de intensidad distinta (0..1); como VIS-10
COMBOS = [("1.0", "dark", False), ("1.1", "dark", False), ("1.2", "dark", False), ("1.0", "light", False),
          ("1.1", "light", False), ("1.2", "light", False), ("1.2", "dark", True)]
FREEZE_CSS = "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}"
VIEWPORT = {"width": 1280, "height": 800}


def platform_key() -> str:
    """Clave de la línea base: sistema + arquitectura (el navegador es siempre Chromium en estas pruebas)."""
    sysname = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(platform.system(), platform.system().lower())
    return f"{sysname}-{platform.machine().lower()}-chromium"


def combo_name(design: str, theme: str, incognito: bool) -> str:
    return f"{design}-{theme}" + ("-incognito" if incognito else "")


def diff_ratio(a: Path, b: Path) -> dict:
    """Compara dos PNG: {ratio, px_changed, size_mismatch}. ratio = intensidad media distinta (0..1)."""
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        return {"ratio": 1.0, "px_changed": 1.0, "size_mismatch": True}
    d = ImageChops.difference(ia, ib)
    h = d.histogram()
    tot = sum(i % 256 * n for i, n in enumerate(h))
    n_px = ia.size[0] * ia.size[1]
    changed = n_px - ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v == 0 else 0).histogram()[255]
    return {"ratio": tot / (n_px * 3 * 255), "px_changed": changed / n_px, "size_mismatch": False}


def write_diff_image(a: Path, b: Path, out: Path) -> None:
    """Imagen de diferencia (píxeles distintos realzados en rojo sobre la captura atenuada)."""
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        ib = ib.resize(ia.size)
    mask = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v else 0)
    base = Image.blend(ib, Image.new("RGB", ib.size, (255, 255, 255)), 0.6)
    base.paste(Image.new("RGB", ib.size, (255, 0, 0)), mask=mask)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out)


def compare_tree(base_dir: Path, new_dir: Path, tol: float = TOL_DEFAULT, diff_dir: Path | None = None) -> list[dict]:
    """Una fila por captura nueva: estado ok | cambiada | sin_base (+ filas «huerfana» por bases sin captura)."""
    rows = []
    for p in sorted(new_dir.rglob("*.png")):
        rel = p.relative_to(new_dir)
        b = base_dir / rel
        if not b.exists():
            rows.append({"captura": str(rel), "estado": "sin_base", "ratio": None})
            continue
        r = diff_ratio(b, p)
        estado = "ok" if r["ratio"] <= tol and not r["size_mismatch"] else "cambiada"
        if estado == "cambiada" and diff_dir is not None:
            write_diff_image(b, p, diff_dir / rel)
        rows.append({"captura": str(rel), "estado": estado, "ratio": round(r["ratio"], 6), "px_changed": round(r["px_changed"], 6),
                     "size_mismatch": r["size_mismatch"]})
    if base_dir.exists():
        have = {r["captura"] for r in rows}
        rows += [{"captura": str(b.relative_to(base_dir)), "estado": "huerfana", "ratio": None}
                 for b in sorted(base_dir.rglob("*.png")) if str(b.relative_to(base_dir)) not in have]
    return rows


def resumen(rows: list[dict]) -> dict:
    c = {k: sum(1 for r in rows if r["estado"] == k) for k in ("ok", "cambiada", "sin_base", "huerfana")}
    c["pasa"] = c["cambiada"] == 0 and c["sin_base"] == 0 and c["ok"] > 0
    return c


def report_md(rows: list[dict], tol: float, plataforma: str) -> str:
    r = resumen(rows)
    out = [f"# Regresión visual — {plataforma}", "", f"Tolerancia: {tol} · ok {r['ok']} · cambiadas {r['cambiada']} · sin base {r['sin_base']} · huérfanas {r['huerfana']}", ""]
    mal = [x for x in rows if x["estado"] != "ok"]
    if not mal:
        out.append("Sin diferencias.")
    else:
        out += ["| captura | estado | ratio |", "|---|---|---|"] + [f"| {x['captura']} | {x['estado']} | {x['ratio'] if x['ratio'] is not None else '—'} |" for x in mal]
    return "\n".join(out) + "\n"


def update_baselines(new_dir: Path, base_dir: Path) -> int:
    """Escritura EXPLÍCITA de la línea base de esta plataforma (sustituye la anterior de esa plataforma)."""
    shutil.rmtree(base_dir, ignore_errors=True)
    shutil.copytree(new_dir, base_dir)
    return sum(1 for _ in base_dir.rglob("*.png"))


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("compare", "update-baselines", "capture"):
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "capture":
        import subprocess
        return subprocess.call([sys.executable, str(ROOT / "tests/e2e/visual_flow.py"), argv[1], argv[2]])
    new = Path(argv[1])
    base = BASE_ROOT / platform_key()
    if cmd == "update-baselines":
        print("línea base escrita:", update_baselines(new, base), "capturas en", base)
        return 0
    tol = float(argv[argv.index("--tol") + 1]) if "--tol" in argv else TOL_DEFAULT
    rep = Path(argv[argv.index("--report") + 1]) if "--report" in argv else None
    rows = compare_tree(base, new, tol, rep / "diff" if rep else None)
    if rep:
        rep.mkdir(parents=True, exist_ok=True)
        (rep / "informe.json").write_text(json.dumps({"plataforma": platform_key(), "tol": tol, "filas": rows, "resumen": resumen(rows)}, ensure_ascii=False, indent=1), encoding="utf-8")
        (rep / "informe.md").write_text(report_md(rows, tol, platform_key()), encoding="utf-8")
    print(report_md(rows, tol, platform_key()))
    return 0 if resumen(rows)["pasa"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
