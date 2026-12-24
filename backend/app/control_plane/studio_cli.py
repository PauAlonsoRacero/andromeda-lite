"""studio_cli.py — `andromeda env` y `andromeda doctor vision`: los entornos desde la terminal, sin abrir la app y sin modelo."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.artifacts import aci, env_bridge, visual
from app.artifacts.store import ArtifactError
from app.artifacts.tools import store
from app.core.egress_bridge import EgressBlocked, bridge
from app.environments import blueprint as B
from app.environments import design_system as D
from app.environments import packs as P
from app.platform_support import paths
from app.vision import core


def _style(a) -> D.Style:
    return D.resolve(a.theme or None, D.BrandStore(paths.data_dir()).get(a.brand) if a.brand else None)


def _blueprint(a) -> tuple[B.Blueprint, list]:
    bp = B.parse(json.loads(sys.stdin.read() if a.archivo == "-" else Path(a.archivo).read_text(encoding="utf-8")))
    return bp, B.lint(bp)


def _themes(_a) -> tuple[object, str]:
    t, m = D.catalog(), D.BrandStore(paths.data_dir()).list()
    return {"themes": t, "brands": m}, "\n".join([f"{x['id']:<18} {x['name']}" for x in t] + [f"{x['id']:<18} {x['name']} (marca)" for x in m])


def _list(_a) -> tuple[object, str]:
    rows = [{k: r.get(k) for k in ("id", "type", "title", "revision")} for r in store().list()]
    return rows, "\n".join(f"{r['id']}  {r['type']:<10} r{r['revision']:<4} {r['title']}" for r in rows) or "No hay artefactos."


def _check_bp(a) -> tuple[object, str]:
    bp, avisos = _blueprint(a)
    return {"ok": True, "env_type": bp.env_type, "sections": len(bp.sections), "warnings": avisos}, "\n".join([f"válido: {bp.env_type}, {len(bp.sections)} secciones", *(f"aviso: {w}" for w in avisos)])


def _create(a) -> tuple[object, str]:
    bp, avisos = _blueprint(a)
    r = aci.assemble(store(), bp, _style(a), preset=a.preset, actor="user")
    return {"id": r["id"], "revision": r["revision"], "warnings": avisos}, "\n".join([f"{r['id']}  {bp.env_type}  {bp.title}", *(f"aviso: {w}" for w in avisos)])


def _inspect(a) -> tuple[object, str]:
    r = aci.inspect(store(), a.id)
    return r, json.dumps(r, ensure_ascii=False, indent=1)


def _measure(a) -> tuple[object, str]:
    r = visual.check(store(), a.id, a.section)
    return r, "\n".join([f"{r['score']}/10 · {'bien' if r['ok'] else 'por corregir'}", *(f" {s['title'] or s['id']} · {f['rule']}: {f['message']}" for s in r["sections"] for f in s["findings"])])


def _export(a) -> tuple[object, str]:
    out = Path(a.out)
    if out.exists():
        raise ArtifactError(f"{out} ya existe; elige otro nombre")
    data, _mime, _name = aci.export(store(), a.id, out.suffix.lstrip(".").lower())
    bridge().guard_download(out.name, data, project="artifacts")
    out.write_bytes(data)
    return {"path": str(out), "bytes": len(data)}, f"{out} · {len(data)} bytes"


def _send(a) -> tuple[object, str]:
    r = env_bridge.send(store(), a.id, a.to, section_id=a.section, style=_style(a) if a.theme or a.brand else None)
    return {"id": r["id"], "type": r["type"], "revision": r["revision"]}, f"{r['id']}  {r['type']}  {r['title']}"


def _restyle(a) -> tuple[object, str]:
    r = aci.restyle(store(), a.id, _style(a))
    return {"id": r["id"], "revision": r["revision"]}, f"{r['id']} · revisión {r['revision']}"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="andromeda env", description=__doc__)
    sub = p.add_subparsers(dest="accion", required=True)

    def orden(nombre: str, ayuda: str, fn, *args: tuple[str, dict], estilo: bool = False) -> None:
        q = sub.add_parser(nombre, help=ayuda)
        for n, k in args:
            q.add_argument(n, **k)
        if estilo:
            q.add_argument("--theme", choices=D.THEME_IDS)
            q.add_argument("--brand", metavar="ID")
        q.add_argument("--json", action="store_true")
        q.set_defaults(fn=fn)
    archivo, aid = ("archivo", {"help": "Blueprint en JSON, o - para la entrada"}), ("id", {"help": "id del artefacto"})
    orden("themes", "temas y marcas", _themes)
    orden("list", "artefactos guardados", _list)
    orden("validate", "comprueba un Blueprint sin montarlo", _check_bp, archivo)
    orden("create", "monta un Blueprint", _create, archivo, ("--preset", {"help": "plantilla de lienzo (diseño)"}), estilo=True)
    orden("inspect", "estructura con ids de sección", _inspect, aid)
    orden("check", "mide cómo queda; sale con 1 si hay algo por corregir", _measure, aid, ("--section", {}))
    orden("export", "guarda un archivo; el formato sale de la extensión", _export, aid, ("--out", {"required": True}))
    orden("send", "lo lleva a otro entorno", _send, aid, ("to", {"choices": B.ENVS}), ("--section", {}), estilo=True)
    orden("restyle", "cambia el tema sin tocar el contenido", _restyle, aid, estilo=True)
    a = p.parse_args(argv)
    try:
        r, texto = a.fn(a)
    except EgressBlocked as exc:
        print(f"✗ {exc}. Descárgalo desde la app para revisarlo y permitirlo.", file=sys.stderr)
        return 1
    except (ArtifactError, ValueError, OSError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else texto)
    return int(a.accion == "check" and not r["ok"])


def doctor_vision(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="andromeda doctor vision", description="Qué motores de documentos y visión están listos y qué se usa sin ellos")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    r = {**core.doctor(), "typst_slides": P.status(P.TYPST_PACKAGES)}
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    for x in [r["typst_slides"], *r["packs"]]:
        print(f" {'✓' if x['state'] == 'ready' else '·'} {x['title']} ({x['license']}): {x['state']}" + (f"\n     → {x['note']}" if x.get("note") and x["state"] != "ready" else ""))
    return 0
