#!/usr/bin/env python3
"""ECO-01: catálogo de skills integradas con procedencia verificable → config/skills/PROCEDENCIA.json + docs/catalogo-skills.md.
Cada skill: origen, licencia, SHA-256 del SKILL.md, nº de casos de evaluación y si cumple la plantilla.
  python scripts/skills_catalog.py            # regenera
  python scripts/skills_catalog.py --check    # falla si algo cambió sin regenerar (CI)
Origen «andromeda» = escrita en este repositorio (licencia del proyecto). Una skill externa solo entra con origen, licencia
permisiva, commit y hash registrados; hoy no hay ninguna (ver docs/catalogo-skills.md).
NEW-110: la categoría config/skills/llm/ tiene su propia procedencia (config/skills/llm/PROCEDENCIA.json, con los casos de las suites
de NEW-112 en eval/skills/<skill>/) y el perfil medido por modelo (config/skills/llm/perfiles-modelos.json, desde eval/results).
Skills adaptadas (30-nov): config/skills/adaptadas/ son skills de terceros con licencia permisiva REESCRITAS para Andromeda. Su procedencia
(repositorio, ruta, commit, autor y licencia de origen) se lee de `metadata.upstream-*` del SKILL.md y se escribe en
config/skills/adaptadas/PROCEDENCIA.json; el texto de las licencias de origen está en config/skills/adaptadas/NOTICE.md.
Plugins de fábrica con gate (01-dic): los de config/plugins/<id>/ que traen `skills/gate.json` (sysadmin-ciberseguridad, mlops-datos,
gobierno-it-y-cumplimiento, operaciones-it, oficina-de-proyectos, documentacion-corporativa, datos-y-negocio, formacion-y-capacitacion) escriben config/plugins/<id>/PROCEDENCIA.json; sus skills son adaptadas (metadata.upstream-*, mismas reglas que
adaptadas/) o propias (metadata.andromeda-authorship, licencia del proyecto) y necesitan suites en eval/skills/<skill>/."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.skills import spec  # noqa: E402
from app.skills.lint import has_errors, lint_folder  # noqa: E402

PERMISIVAS = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0"}
OUT_JSON, OUT_MD = ROOT / "config/skills/PROCEDENCIA.json", ROOT / "docs/catalogo-skills.md"
LLM_DIR = ROOT / "config/skills/llm"
LLM_JSON, LLM_PROFILES = LLM_DIR / "PROCEDENCIA.json", LLM_DIR / "perfiles-modelos.json"
ADAP_DIR = ROOT / "config/skills/adaptadas"
ADAP_JSON = ADAP_DIR / "PROCEDENCIA.json"
PLUG_DIR = ROOT / "config/plugins"
UPSTREAM = ("upstream-repo", "upstream-path", "upstream-commit", "upstream-license", "upstream-author")


def _evals(name: str) -> int:
    f = ROOT / "eval/skills" / f"{name}.jsonl"
    return len([x for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]) if f.exists() else 0


def build() -> dict:
    items = {}
    for d in sorted((ROOT / "config/skills").iterdir()):
        if not (d / "SKILL.md").is_file():
            continue
        raw = (d / "SKILL.md").read_bytes()
        pr = spec.parse_text(raw.decode("utf-8"), d.name)
        sk = pr.skill or {}
        items[d.name] = {
            "origen": "andromeda", "licencia": sk.get("license", ""), "commit": "", "verificada": True,
            "sha256": hashlib.sha256(raw).hexdigest(), "evaluacion_casos": _evals(d.name),
            "plantilla_ok": not has_errors(lint_folder(d, strict=True, plantilla=True)),
            "ejecutable": any(spec.is_script(f) for f in spec.list_files(d)),
        }
    return {"version": 1, "skills": items}


def _suites(name: str) -> int:
    """NEW-112: nº de consultas de la suite de activación + casos de la de calidad (0 si falta alguna de las dos)."""
    d = ROOT / "eval/skills" / name
    try:
        act = json.loads((d / "activacion.json").read_text(encoding="utf-8"))
        cal = json.loads((d / "evals.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return len(act.get("train", [])) + len(act.get("validation", [])) + len(cal.get("evals", []))


def build_llm() -> dict:
    items = {}
    if LLM_DIR.is_dir():
        for d in sorted(LLM_DIR.iterdir()):
            if not (d / "SKILL.md").is_file():
                continue
            raw = (d / "SKILL.md").read_bytes()
            sk = spec.parse_text(raw.decode("utf-8"), d.name).skill or {}
            items[d.name] = {"origen": "andromeda", "licencia": sk.get("license", ""), "commit": "", "verificada": True,
                             "sha256": hashlib.sha256(raw).hexdigest(), "evaluacion_casos": _suites(d.name),
                             "version": (sk.get("metadata") or {}).get("version", ""),
                             "plantilla_ok": not has_errors(lint_folder(d, strict=True, plantilla=True)),
                             "ejecutable": any(spec.is_script(f) for f in spec.list_files(d))}
    return {"version": 1, "categoria": "llm", "skills": items}


def build_adaptadas() -> dict:
    """Skills de terceros adaptadas: solo entran con licencia permisiva de origen y procedencia completa (si falta algo, `--check` falla)."""
    items = {}
    if ADAP_DIR.is_dir():
        for d in sorted(ADAP_DIR.iterdir()):
            if not (d / "SKILL.md").is_file():
                continue
            raw = (d / "SKILL.md").read_bytes()
            sk = spec.parse_text(raw.decode("utf-8"), d.name).skill or {}
            m = sk.get("metadata") or {}
            repo = m.get("upstream-repo", "")
            items[d.name] = {"origen": "externa-adaptada", "licencia": sk.get("license", ""), "licencia_origen": m.get("upstream-license", ""),
                             "repositorio": repo, "url": f"https://github.com/{repo}" if repo else "", "ruta_origen": m.get("upstream-path", ""),
                             "commit": m.get("upstream-commit", ""), "autor": m.get("upstream-author", ""),
                             "adaptacion": m.get("upstream-adaptation", ""), "verificada": True,
                             "sha256": hashlib.sha256(raw).hexdigest(), "evaluacion_casos": _suites(d.name),
                             "version": m.get("version", ""), "red": m.get("andromeda-network", ""),
                             "plantilla_ok": not has_errors(lint_folder(d, strict=True, plantilla=True)),
                             "ejecutable": any(spec.is_script(f) for f in spec.list_files(d))}
    return {"version": 1, "categoria": "adaptadas", "skills": items}


def adaptadas_ok(data: dict) -> list[str]:
    """Reglas de entrada de una skill externa adaptada (las comprueba `--check`)."""
    err = []
    for n, v in data["skills"].items():
        faltan = [k for k in ("repositorio", "ruta_origen", "commit", "autor", "licencia_origen") if not v.get(k)]
        if faltan:
            err.append(f"{n}: falta procedencia ({', '.join(faltan)})")
        if v.get("licencia_origen") not in PERMISIVAS or v.get("licencia") not in PERMISIVAS:
            err.append(f"{n}: licencia no permisiva ({v.get('licencia_origen')} → {v.get('licencia')})")
        if len(v.get("commit", "")) != 40:
            err.append(f"{n}: el commit de origen debe ser el SHA completo")
        if not v.get("plantilla_ok") or v.get("ejecutable"):
            err.append(f"{n}: no cumple la plantilla o trae scripts ejecutables")
        if v.get("evaluacion_casos", 0) < 17:
            err.append(f"{n}: faltan suites de evaluación en eval/skills/{n}/")
    return err


def plugins_con_gate() -> list[Path]:
    """Plugins propios cuyas skills pasan por el gate NEW-112 (traen skills/gate.json)."""
    if not PLUG_DIR.is_dir():
        return []
    return [d for d in sorted(PLUG_DIR.iterdir()) if d.name != "claude" and (d / "skills" / "gate.json").is_file()]


def build_plugin(pdir: Path) -> dict:
    items = {}
    for d in sorted((pdir / "skills").iterdir()):
        if not (d / "SKILL.md").is_file():
            continue
        raw = (d / "SKILL.md").read_bytes()
        sk = spec.parse_text(raw.decode("utf-8"), d.name).skill or {}
        m = sk.get("metadata") or {}
        repo = m.get("upstream-repo", "")
        v = {"origen": "externa-adaptada" if repo else "andromeda", "licencia": sk.get("license", ""),
             "sha256": hashlib.sha256(raw).hexdigest(), "evaluacion_casos": _suites(d.name), "version": m.get("version", ""),
             "red": m.get("andromeda-network", ""), "verificada": True,
             "plantilla_ok": not has_errors(lint_folder(d, strict=True, plantilla=True)),
             "ejecutable": any(spec.is_script(f) for f in spec.list_files(d))}
        if repo:
            v.update({"licencia_origen": m.get("upstream-license", ""), "repositorio": repo, "url": f"https://github.com/{repo}",
                      "ruta_origen": m.get("upstream-path", ""), "commit": m.get("upstream-commit", ""), "autor": m.get("upstream-author", ""),
                      "adaptacion": m.get("upstream-adaptation", "")})
        else:
            v["autoria"] = m.get("andromeda-authorship", "")
        items[d.name] = v
    return {"version": 1, "categoria": f"plugin:{pdir.name}", "skills": items}


def plugin_ok(data: dict) -> list[str]:
    """Adaptadas: mismas reglas que adaptadas/. Propias: autoría declarada, licencia permisiva, plantilla, sin scripts ni red, suites."""
    adap = {n: v for n, v in data["skills"].items() if v["origen"] == "externa-adaptada"}
    err = adaptadas_ok({"skills": adap})
    for n, v in data["skills"].items():
        if v["origen"] != "externa-adaptada":
            if not v.get("autoria"):
                err.append(f"{n}: propia sin metadata.andromeda-authorship (o adaptada sin upstream-*)")
            if v.get("licencia") not in PERMISIVAS:
                err.append(f"{n}: licencia no permisiva ({v.get('licencia')})")
            if not v.get("plantilla_ok") or v.get("ejecutable"):
                err.append(f"{n}: no cumple la plantilla o trae scripts ejecutables")
            if v.get("evaluacion_casos", 0) < 17:
                err.append(f"{n}: faltan suites de evaluación en eval/skills/{n}/")
        if v.get("red") != "none":
            err.append(f"{n}: debe declarar andromeda-network: none")
    return [f"{data['categoria']}: {e}" for e in err]


def build_profiles() -> dict:
    from app.skills import llm_profiles
    return llm_profiles.build_from_results(ROOT / "eval/results")


def markdown(data: dict, adap: dict | None = None, plugs: list[dict] | None = None) -> str:
    L = ["# Catálogo de skills integradas (ECO-01)", "",
         "Generado por `scripts/skills_catalog.py`; no editar a mano. Procedencia en `config/skills/PROCEDENCIA.json`.", "",
         "| Skill | Origen | Licencia | Casos de evaluación | Plantilla | Ejecutable | SHA-256 |", "|---|---|---|---|---|---|---|"]
    for n, v in data["skills"].items():
        L.append(f"| `{n}` | {v['origen']} | {v['licencia']} | {v['evaluacion_casos']} | {'sí' if v['plantilla_ok'] else 'no'} | "
                 f"{'sí' if v['ejecutable'] else 'no'} | `{v['sha256'][:12]}` |")
    L += ["", "## Reglas", "- Plantilla: descripción con qué y cuándo; procedimiento; `## Cuándo no usarla`, `## Formato de salida`, `## Verificación` (lint estricto en CI).",
          "- Licencias permitidas: " + ", ".join(sorted(PERMISIVAS)) + ". Sin licencia clara no entra contenido.",
          "- Ninguna skill integrada lleva scripts ejecutables, y `autoenable` solo aplica a origen verificado.",
          "- **Skills externas**: solo como ADAPTACIÓN reescrita en `config/skills/adaptadas/` (licencia de origen permisiva, repositorio, ruta, commit completo y autor en `metadata.upstream-*`; licencias de origen en `config/skills/adaptadas/NOTICE.md`). Se activan solas solo tras pasar el gate NEW-112 con un modelo real (`gate.json`); hasta entonces, con `/nombre`. El importador (`scripts/import_claude_catalog.py`) y el escáner SEC-10 siguen aplicándose a lo importado.",
          "- Las skills de los plugins propios (`config/plugins/<plugin>/skills`, salvo `claude/`) pasan el lint estricto con plantilla (30-nov, ampliadas el 01-dic con el enfoque de empresa); las de `config/plugins/claude` son copia sin modificar de sus autores y no se reescriben."]
    if adap and adap["skills"]:
        L += ["", "## Skills adaptadas de terceros (`config/skills/adaptadas/`)", "",
              "Reescritas para modelos locales; no son copia literal. Sin red (`andromeda-network: none`) y sin scripts.", "",
              "| Skill | Origen | Ruta de origen | Commit | Autor | Licencia | Casos | SHA-256 |", "|---|---|---|---|---|---|---|---|"]
        for n, v in adap["skills"].items():
            L.append(f"| `{n}` | {v['repositorio']} | `{v['ruta_origen']}` | `{v['commit'][:7]}` | {v['autor']} | "
                     f"{v['licencia_origen']} → {v['licencia']} | {v['evaluacion_casos']} | `{v['sha256'][:12]}` |")
    if plugs:
        L += ["", "## Skills de plugins de fábrica con gate (`config/plugins/<plugin>/skills`, 01-dic)", "",
              "Desactivados por defecto; aunque se active el plugin, cada skill sigue pendiente (solo con «/nombre») hasta que un gate NEW-112 "
              "con modelo real se registre en `skills/gate.json` del plugin. Procedencia en `config/plugins/<plugin>/PROCEDENCIA.json` y "
              "licencias en su `NOTICE.md`.", "",
              "| Plugin | Skill | Tipo | Origen | Licencia | Casos | SHA-256 |", "|---|---|---|---|---|---|---|"]
        for pd in plugs:
            pid = pd["categoria"].split(":", 1)[1]
            for n, v in pd["skills"].items():
                tipo = "adaptada" if v["origen"] == "externa-adaptada" else "propia"
                org = f"{v['repositorio']} `{v['ruta_origen']}` @ `{v['commit'][:7]}`" if tipo == "adaptada" else "Andromeda"
                lic = f"{v['licencia_origen']} → {v['licencia']}" if tipo == "adaptada" else v["licencia"]
                L.append(f"| `{pid}` | `{n}` | {tipo} | {org} | {lic} | {v['evaluacion_casos']} | `{v['sha256'][:12]}` |")
    return "\n".join(L) + "\n"


def main() -> int:
    data = build()
    js = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    llm = build_llm()
    adap = build_adaptadas()
    errores = adaptadas_ok(adap)
    plugs = [(d, build_plugin(d)) for d in plugins_con_gate()]
    for _, pd in plugs:
        errores += plugin_ok(pd)
    for e in errores:
        print(e if e.startswith("plugin:") else f"adaptadas: {e}")
    extra = {}
    if llm["skills"]:
        extra = {LLM_JSON: json.dumps(llm, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                 LLM_PROFILES: json.dumps(build_profiles(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"}
    if adap["skills"]:
        extra[ADAP_JSON] = json.dumps(adap, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    for d, pd in plugs:
        extra[d / "PROCEDENCIA.json"] = json.dumps(pd, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    md = markdown(data, adap, [pd for _, pd in plugs])
    if "--check" in sys.argv:
        ok = OUT_JSON.exists() and OUT_JSON.read_text(encoding="utf-8") == js and OUT_MD.exists() and OUT_MD.read_text(encoding="utf-8") == md
        ok = ok and all(p.exists() and p.read_text(encoding="utf-8") == t for p, t in extra.items())
        ok = ok and not errores
        print("catálogo OK" if ok else "catálogo desfasado o skills adaptadas sin procedencia: ejecuta scripts/skills_catalog.py")
        return 0 if ok else 1
    if errores:
        return 1
    OUT_JSON.write_text(js, encoding="utf-8")
    OUT_MD.write_text(md, encoding="utf-8")
    for p, t in extra.items():
        p.write_text(t, encoding="utf-8")
    print(f"{len(data['skills'])} skills catalogadas" + (f" + {len(llm['skills'])} en llm/" if llm["skills"] else "")
          + (f" + {len(adap['skills'])} en adaptadas/" if adap["skills"] else "")
          + (f" + {sum(len(pd['skills']) for _, pd in plugs)} en {len(plugs)} plugins con gate" if plugs else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
