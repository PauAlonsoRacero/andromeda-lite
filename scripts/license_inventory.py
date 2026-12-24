#!/usr/bin/env python3
"""license_inventory.py — AD4 GP-01: inventario de licencias SIN RED, con política y avisos de terceros.

Complementa `gen_third_party.py` (que sigue generando THIRD_PARTY_LICENSES.md y consulta PyPI):
  · Dependencias que se DISTRIBUYEN: Python (unión de `backend/locks/*.txt`, sin dev-/e2e-) y npm de producción (`frontend/package-lock.json`),
    más los componentes aparte (`gen_third_party.EXTRA`).
  · Licencia Python sin red, en orden: instantánea THIRD_PARTY_LICENSES.md con la MISMA versión del lock → metadatos instalados →
    `LICENCIAS_CONOCIDAS` → instantánea de otra versión. Si nada la da: «SIN LICENCIA DECLARADA».
  · Política (`classify`): permisiva → ok · copyleft débil (MPL, LGPL, EPL…) → aviso · copyleft FUERTE (GPL, AGPL, SSPL, EUPL, BUSL,
    CC-BY-NC/SA, Commons Clause) → falla · sin licencia o no reconocida → falla. `A OR B` toma la mejor alternativa; `A AND B`, `;` y `,` la peor.
    Una excepción solo vale con motivo escrito (`EXCEPCIONES`) y se lista siempre.
  · Genera `THIRD_PARTY_NOTICES.md` (determinista, sin fechas); `--check` falla con violaciones o si el archivo está desactualizado.
  · `review_candidate(licencia)`: revisión ANTES de incorporar código externo (AGPL: solo proceso externo; sin licencia: no se copia).
Uso:  python scripts/license_inventory.py --check | --write | --json | --review "AGPL-3.0"
Sin dependencias nuevas, sin red, sin telemetría."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTICES = "THIRD_PARTY_NOTICES.md"
SNAPSHOT = "THIRD_PARTY_LICENSES.md"
LOCK_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")
SIN_LIC = "SIN LICENCIA DECLARADA"

EXCEPCIONES: dict[str, str] = {
    "pyinstaller": "ADR-017: GPL-2.0 con excepción del bootloader; solo herramienta de construcción, no se redistribuye aparte",
    "pyinstaller-hooks-contrib": "ADR-017: doble Apache-2.0 / GPL-2.0; solo herramienta de construcción",
    "tld": "ADR-005: licencia triple MPL-1.1 / GPL-2.0 / LGPL-2.1; se usa bajo la alternativa no fuerte",
    "pypdfium2": "REVISIÓN HUMANA PENDIENTE: declara «BSD-3-Clause, Apache-2.0, dependency licenses» (las de PDFium y dependencias empaquetadas); sin ADR",
}
LICENCIAS_CONOCIDAS = {"clr-loader": "MIT"}

_PERMISIVA = re.compile(
    r"^(mit([- ]0|[- ]cmu| license)?|([0-4][- ]clause )?(new |simplified )?bsd([- ]?[0-4]([- ]clause)?)?( license| licence)?|0bsd|isc( license( \(iscl\))?)?|hpnd|apache([- ]?2\.0| software license| license)?( 2\.0)?|"
    r"psf([- ]2\.0)?|python software foundation license|python-2\.0|cnri-python|zlib|(the )?unlicense|cc0-1\.0|public domain|ofl-1\.1|"
    r"sil open font license.*|bitstream vera license|blueoak-1\.0\.0|wtfpl|bsl-1\.0|boost software license.*)$", re.I)
_DEBIL = re.compile(r"(mpl|mozilla public|lgpl|lesser general public|library general public|\bepl|eclipse public|cddl|cpl-1)", re.I)
_FUERTE = re.compile(r"(agpl|affero|\bgpl|gnu general public|gnu public|sspl|server side public|eupl|european union public|busl|business source|"
                     r"commons clause|cc-by-nc|cc-by-sa|noncommercial|non-commercial|osl-3|reciprocal)", re.I)
_SIN = re.compile(r"^(|unknown|desconocida|none|n/a|ver los archivos originales|proprietary|see license.*|sin licencia.*)$", re.I)
RANGO = {"ok": 0, "weak": 1, "strong": 3, "unknown": 4}


def norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


def _atom(t: str) -> str:
    t = t.strip()
    if t.startswith("(") and t.endswith(")") and t.count("(") == 1:
        t = t[1:-1].strip()
    if _SIN.match(t):
        return "unknown"
    if _DEBIL.search(t) and not re.search(r"\bgpl|gnu general", re.sub(r"lgpl|lesser general", "", t, flags=re.I), re.I):
        return "weak"
    if _FUERTE.search(t):
        return "strong"
    return "ok" if _PERMISIVA.match(t) else "unknown"


def classify(expr: str | None) -> dict:
    """{verdict: ok|weak|strong|unknown, missing, parts}. OR → mejor alternativa; AND / «;» / «,» → peor."""
    e = (expr or "").strip()
    if _SIN.match(e):
        return {"verdict": "unknown", "missing": True, "parts": []}
    if e.startswith("(") and e.endswith(")") and e.count("(") == 1:
        e = e[1:-1]
    best, parts = None, []
    for alt in re.split(r"\s+OR\s+", e):
        peor = "ok"
        for a in re.split(r"\s+AND\s+|;|,", alt):
            if not a.strip():
                continue
            v = _atom(a)
            parts.append({"text": a.strip(), "verdict": v})
            if RANGO[v] > RANGO[peor]:
                peor = v
        best = peor if best is None or RANGO[peor] < RANGO[best] else best
    return {"verdict": best or "unknown", "missing": False, "parts": parts}


def _snapshot(root: Path) -> dict[str, tuple[str, str]]:
    f = Path(root) / SNAPSHOT
    out: dict[str, tuple[str, str]] = {}
    if not f.is_file():
        return out
    sec = ""
    for ln in f.read_text(encoding="utf-8").splitlines():
        if ln.startswith("## "):
            sec = ln[3:].strip()
        elif sec == "Python" and ln.startswith("|") and not ln.startswith("|---") and not ln.startswith("| Paquete"):
            c = [x.strip() for x in ln.strip().strip("|").split("|")]
            if len(c) >= 3:
                out[norm(c[0])] = (c[1], c[2])
    return out


def _installed(dists=None) -> dict[str, tuple[str, str]]:
    import importlib.metadata as md
    out: dict[str, tuple[str, str]] = {}
    for d in (dists if dists is not None else md.distributions()):
        meta = d.metadata
        name = meta["Name"]
        if not name:
            continue
        lic = (meta.get("License-Expression") or "").strip()
        if not lic:
            clasif = [c.split("::")[-1].strip() for c in (meta.get_all("Classifier") or []) if c.startswith("License ::") and "OSI Approved" not in c.split("::")[-1]]
            raw = (meta.get("License") or "").strip()
            first = raw.splitlines()[0] if raw else ""
            lic = "; ".join(clasif) or (first if len(first) < 120 else "")
        out[norm(name)] = (d.version, lic)
    return out


def lock_packages(root: Path) -> dict[str, tuple[str, str]]:
    nombres: dict[str, tuple[str, str]] = {}
    d = Path(root) / "backend" / "locks"
    for f in sorted(d.glob("*.txt")) if d.is_dir() else []:
        if f.name.startswith(("dev-", "e2e-")):
            continue
        for ln in f.read_text(encoding="utf-8").splitlines():
            m = LOCK_LINE.match(ln.strip())
            if m:
                nombres[norm(m.group(1))] = (m.group(1), m.group(2))
    return nombres


def python_rows(root: Path, dists=None) -> list[dict]:
    snap, inst = _snapshot(root), _installed(dists)
    rows = []
    for k, (n, v) in sorted(lock_packages(root).items()):
        lic, src = "", "none"
        if k in snap and snap[k][0] == v and snap[k][1] and not _SIN.match(snap[k][1]):
            lic, src = snap[k][1], "snapshot"
        elif k in inst and inst[k][1]:
            lic, src = inst[k][1], "installed"
        elif k in LICENCIAS_CONOCIDAS:
            lic, src = LICENCIAS_CONOCIDAS[k], "known"
        elif k in snap and snap[k][1] and not _SIN.match(snap[k][1]):
            lic, src = snap[k][1], "snapshot-other-version"
        rows.append({"eco": "python", "name": n, "version": v, "license": lic or SIN_LIC, "source": src})
    return rows


def npm_rows(root: Path) -> list[dict]:
    f = Path(root) / "frontend" / "package-lock.json"
    if not f.is_file():
        return []
    lock = json.loads(f.read_text(encoding="utf-8"))
    rows = []
    for ruta, info in sorted(lock.get("packages", {}).items()):
        if not ruta or info.get("dev") or info.get("devOptional"):
            continue
        lic = info.get("license")
        if not lic:
            pj = Path(root) / "frontend" / ruta / "package.json"
            if pj.is_file():
                try:
                    lic = json.loads(pj.read_text(encoding="utf-8")).get("license")
                except ValueError:
                    lic = None
        if isinstance(lic, dict):
            lic = lic.get("type")
        if isinstance(lic, list):
            lic = " OR ".join(str(x.get("type") if isinstance(x, dict) else x) for x in lic)
        rows.append({"eco": "npm", "name": ruta.split("node_modules/")[-1], "version": info.get("version", "?"), "license": str(lic) if lic else SIN_LIC, "source": "lock"})
    return rows


def _extra() -> list[tuple]:
    try:
        spec = importlib.util.spec_from_file_location("gen_third_party", ROOT / "scripts" / "gen_third_party.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return list(m.EXTRA)
    except Exception:                                                     # noqa: BLE001
        return []


def evaluate(rows: list[dict]) -> dict:
    viol, avisos, anot = [], [], []
    for r in rows:
        c = classify(r["license"])
        exc = EXCEPCIONES.get(norm(r["name"])) if r["eco"] == "python" else None
        anot.append({**r, "verdict": c["verdict"], "exception": exc})
        if c["verdict"] == "ok":
            continue
        base = {"name": r["name"], "version": r["version"], "license": r["license"]}
        if exc:
            avisos.append({**base, "kind": "exception", "why": exc})
        elif c["verdict"] == "weak":
            avisos.append({**base, "kind": "weak-copyleft", "why": "copyleft débil: sin modificar ni copiar su código; revisar al incorporar cambios"})
        else:
            viol.append({**base, "reason": ("sin licencia declarada" if c["missing"] else "copyleft fuerte no permitido" if c["verdict"] == "strong"
                                            else "licencia no reconocida / no permitida")})
    return {"violations": viol, "warnings": avisos, "rows": anot}


def render_notices(rows: list[dict], extra: list[tuple] | None = None) -> str:
    ev = evaluate(rows)
    L = ["# Avisos de terceros (THIRD_PARTY_NOTICES)", "",
         "Generado por `scripts/license_inventory.py --write`; **no lo edites a mano**. Andromeda Lite es MIT (ver `LICENSE`). "
         "Lista las dependencias que se distribuyen (Python según `backend/locks/`, npm de producción) con su licencia declarada y la política aplicada. "
         "El texto completo de cada licencia va con el paquete correspondiente.", "",
         "Política: permisivas (MIT, BSD, Apache-2.0, ISC, PSF, OFL…) admitidas · copyleft débil (MPL, LGPL…) con aviso · "
         "copyleft fuerte (GPL, AGPL, SSPL, EUPL, BUSL, CC-BY-NC/SA) y paquetes sin licencia declarada: NO permitidos salvo excepción escrita.", ""]
    if ev["warnings"]:
        L += ["## Avisos y excepciones", "", "| Paquete | Versión | Licencia | Motivo |", "|---|---|---|---|"]
        L += [f"| {w['name']} | {w['version']} | {w['license']} | {w['why']} |" for w in sorted(ev["warnings"], key=lambda x: x["name"].lower())]
        L += [""]
    for eco, titulo in (("python", "Python"), ("npm", "npm (producción)")):
        L += [f"## {titulo}", "", "| Paquete | Versión | Licencia |", "|---|---|---|"]
        L += [f"| {r['name']} | {r['version']} | {r['license']} |" for r in rows if r["eco"] == eco]
        L += [""]
    if extra:
        L += ["## Componentes incluidos o instalados aparte", "", "| Componente | Versión | Licencia | Nota |", "|---|---|---|---|"]
        L += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in extra]
        L += [""]
    L += ["## Antes de incorporar código externo", "",
          "1. Comprueba su licencia leyendo el archivo de licencia del proyecto (no el README ni lo que diga un tercero).",
          "2. Sin licencia: no se copia. AGPL/GPL: no se enlaza ni se copia; solo como proceso externo con interfaz estable.",
          "3. Las ideas pueden reutilizarse; el código no sin comprobar compatibilidad. Si se admite, añade la dependencia al lock y regenera este archivo.", ""]
    return "\n".join(L)


def review_candidate(license_id: str | None, *, vendored: bool = False) -> dict:
    c = classify(license_id)
    v = c["verdict"]
    if c["missing"]:
        return {"allowed": False, "mode": "none", "reason": "sin licencia declarada o sin leer: no se copia ni se enlaza hasta comprobarla"}
    if v == "ok":
        return {"allowed": True, "mode": "copy-or-link", "reason": "permisiva: conserva el aviso de copyright y regenera los avisos"}
    if v == "weak":
        return {"allowed": not vendored, "mode": "link-unmodified", "reason": "copyleft débil: puede enlazarse sin modificar; no copies su código dentro del repositorio"}
    if v == "strong":
        return {"allowed": False, "mode": "external-process-only", "reason": "copyleft fuerte (p. ej. AGPL): solo como proceso externo; ni se copia ni se enlaza"}
    return {"allowed": False, "mode": "none", "reason": "licencia no reconocida: revisión humana antes de usarla"}


def build(root: Path = ROOT, dists=None) -> dict:
    root = Path(root)
    rows = python_rows(root, dists) + npm_rows(root)
    ev = evaluate(rows)
    text = render_notices(rows, _extra() if root.resolve() == ROOT else [])
    f = root / NOTICES
    stale = (not f.is_file()) or f.read_text(encoding="utf-8") != text
    return {**ev, "notices": text, "stale": stale, "counts": {"python": sum(r["eco"] == "python" for r in rows), "npm": sum(r["eco"] == "npm" for r in rows)}}


def main(argv: list[str], root: Path = ROOT) -> int:
    if "--review" in argv:
        i = argv.index("--review")
        print(json.dumps(review_candidate(argv[i + 1] if i + 1 < len(argv) else None), ensure_ascii=False))
        return 0
    rep = build(root)
    if "--write" in argv:
        (root / NOTICES).write_text(rep["notices"], encoding="utf-8")
        rep["stale"] = False
        print(f"escrito {NOTICES}")
    if "--json" in argv:
        print(json.dumps({k: v for k, v in rep.items() if k not in ("notices", "rows")}, ensure_ascii=False, indent=1))
    for v in rep["violations"]:
        print(f"VIOLACIÓN: {v['name']} {v['version']}: {v['license']} — {v['reason']}")
    for w in rep["warnings"]:
        print(f"AVISO ({w['kind']}): {w['name']} {w['version']}: {w['license']}")
    if rep["stale"]:
        print(f"{NOTICES} desactualizado: ejecuta scripts/license_inventory.py --write")
    if "--check" in argv:
        return 1 if rep["violations"] or rep["stale"] else 0
    return 1 if rep["violations"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
