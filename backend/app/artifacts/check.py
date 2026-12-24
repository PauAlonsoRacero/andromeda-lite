"""check.py — ART2-025: `artifact_check` (hallazgos VERIFICABLES, no opiniones), vista previa PNG y bucle «Arreglar con IA» con límite de intentos.

Cada hallazgo apunta a una ruta del contenido y trae la evidencia que lo hace comprobable. Reglas:
  · cell_error     hoja: celdas que evalúan a #REF!, #DIV/0!, #NAME?, #VALUE!, #ERR!
  · text_overflow  presentación: texto que el PDF/PPTX RECORTA (límites de `kinds/slides._pdf`: título 70, viñeta 110, columna 55, celda 24);
                   diseño: texto cuya anchura estimada excede su caja, o capa fuera del lienzo
  · empty_slide    presentación: diapositiva sin contenido para su diseño
  · low_contrast   texto/fondo < 4.5:1 (WCAG AA) en el tema de la presentación o en los tokens del diseño
  · asset_missing  imagen que la diapositiva o el documento necesitan y no está (o su hash no coincide)
La vista previa PNG es una aproximación en Pillow (NO es WebView ni LibreOffice: G-10).
"""
from __future__ import annotations

import io
import json
import re

from app.environments import color as _color

CELL_ERRORS = ("#REF!", "#DIV/0!", "#NAME?", "#VALUE!", "#ERR!", "#CIRC!")
LIM_TITLE, LIM_BULLET, LIM_COL, LIM_CELL = 70, 110, 55, 24
MAX_FIX_ATTEMPTS = 3
MAX_FINDINGS = 200


def _f(rule: str, where: str, message: str, severity: str = "error", **ev) -> dict:
    return {"rule": rule, "severity": severity, "where": where, "message": message, "evidence": ev}


def contrast(a: str, b: str) -> float:
    return round(_color.contrast(a, b), 2)


def _hex(v) -> str | None:
    return _color.hex6(v) if isinstance(v, str) else None


def _check_sheet(art: dict) -> list[dict]:
    from app.artifacts.kinds import sheet
    from app.artifacts.kinds.sheet import col_name
    out = []
    for r, row in enumerate(sheet.evaluate(art["content"])):
        for c, v in enumerate(row):
            if isinstance(v, str) and v.strip() in CELL_ERRORS:
                out.append(_f("cell_error", f"/rows/{r}/{c}", f"la celda {col_name(c)}{r + 1} da {v.strip()}", value=v.strip(), formula=art["content"]["rows"][r][c]))
    return out


def _empty_slide(s: dict) -> str | None:
    lay = s.get("layout")
    if not str(s.get("title", "")).strip():
        return "sin título"
    if lay == "bullets" and not s.get("bullets"):
        return "diseño «bullets» sin viñetas"
    if lay == "two_columns" and not (s.get("left") or s.get("right")):
        return "diseño «two_columns» sin columnas"
    if lay == "chart" and not ((s.get("chart") or {}).get("series")):
        return "diseño «chart» sin series"
    if lay == "table" and not ((s.get("table") or {}).get("rows")):
        return "diseño «table» sin filas"
    if lay == "quote" and not s.get("quote"):
        return "diseño «quote» sin cita"
    if lay == "kpi" and not s.get("kpis"):
        return "diseño «kpi» sin cifras"
    if lay == "timeline" and not s.get("steps"):
        return "diseño «timeline» sin pasos"
    if lay == "cards" and not s.get("cards"):
        return "diseño «cards» sin tarjetas"
    if lay == "agenda" and not s.get("bullets"):
        return "diseño «agenda» sin puntos"
    return None


def _check_slides(art: dict) -> list[dict]:
    c, out = art["content"], []
    for i, s in enumerate(c.get("slides", [])):
        p = f"/slides/{i}"
        why = _empty_slide(s)
        if why:
            out.append(_f("empty_slide", p, f"diapositiva {i + 1} vacía: {why}", layout=s.get("layout")))
        if s.get("layout") == "image" and not s.get("image"):
            out.append(_f("asset_missing", f"{p}/image", f"la diapositiva {i + 1} es de imagen y no tiene imagen (logo/imagen ausente)", layout="image"))
        if len(str(s.get("title", ""))) > LIM_TITLE:
            out.append(_f("text_overflow", f"{p}/title", f"el título de la diapositiva {i + 1} tiene {len(s['title'])} caracteres y el PDF recorta a {LIM_TITLE}", length=len(s["title"]), limit=LIM_TITLE))
        for key, lim in (("bullets", LIM_BULLET), ("left", LIM_COL), ("right", LIM_COL)):
            for j, b in enumerate(s.get(key) or []):
                if len(str(b)) > lim:
                    out.append(_f("text_overflow", f"{p}/{key}/{j}", f"texto de {len(b)} caracteres en la diapositiva {i + 1} (el PDF recorta a {lim})", length=len(b), limit=lim))
        for r, row in enumerate((s.get("table") or {}).get("rows") or []):
            for k, cell in enumerate(row):
                if len(str(cell)) > LIM_CELL:
                    out.append(_f("text_overflow", f"{p}/table/rows/{r}/{k}", f"celda de {len(str(cell))} caracteres (el PDF recorta a {LIM_CELL})", length=len(str(cell)), limit=LIM_CELL))
    th = c.get("theme") or {}
    t, b, pr = _hex(th.get("text")), _hex(th.get("background")), _hex(th.get("primary"))
    if t and b and (r := contrast(t, b)) < 4.5:
        out.append(_f("low_contrast", "/theme", f"contraste texto/fondo {r}:1 (mínimo 4.5:1)", ratio=r, foreground=t, background=b))
    if pr and b and (r := contrast(pr, b)) < 3.0:
        out.append(_f("low_contrast", "/theme/primary", f"contraste título/fondo {r}:1 (mínimo 3:1 para texto grande)", severity="warn", ratio=r, foreground=pr, background=b))
    return out


def _check_docs(art: dict, store=None) -> list[dict]:
    out, names = [], {a.get("name") for a in art.get("assets", [])}
    for i, b in enumerate(art["content"].get("blocks", [])):
        if b.get("type") == "image":
            p = str(b.get("path") or "")
            if not p or (p not in names and not p.startswith("data:image/")):
                out.append(_f("asset_missing", f"/blocks/{i}/path", f"el bloque {i + 1} apunta a «{p[:60]}», que no está entre los assets", path=p[:60]))
            elif store is not None and p in names:
                try:
                    _p, _m, ok = store.asset_verified(art["id"], p)
                except Exception:                                                    # noqa: BLE001
                    ok = False
                if not ok:
                    out.append(_f("asset_missing", f"/blocks/{i}/path", f"el asset «{p}» no existe o su hash no coincide", path=p))
        elif b.get("type") == "paragraph" and len(str(b.get("text", ""))) > 2000:
            out.append(_f("text_overflow", f"/blocks/{i}/text", "párrafo de más de 2000 caracteres", severity="warn", length=len(b["text"])))
    return out


def _check_design(art: dict) -> list[dict]:
    out = []
    for bi, b in enumerate(art["content"].get("artboards", [])):
        W, H = int(b["width"]), int(b["height"])
        bg = _hex(b.get("background") or "#ffffff") or "#ffffff"
        for li, ly in enumerate(b.get("layers") or []):
            p = f"/artboards/{bi}/layers/{li}"
            if ly["x"] + ly["w"] < 0 or ly["y"] + ly["h"] < 0 or ly["x"] > W or ly["y"] > H:
                out.append(_f("text_overflow", p, f"la capa «{ly.get('name') or ly['id']}» queda totalmente fuera del lienzo", x=ly["x"], y=ly["y"]))
            elif ly["type"] == "text" and ly.get("text"):
                fs = float(ly.get("fontSize", 24))
                est = max((len(line) for line in str(ly["text"]).split("\n")), default=0) * fs * 0.55
                lines = str(ly["text"]).count("\n") + 1
                if est > ly["w"] * 1.05 and ly["w"] > 0 and not ("\n" in str(ly["text"])) and est > W:
                    out.append(_f("text_overflow", p, f"texto de ~{int(est)} px en un lienzo de {W} px", estimated=int(est), canvas=W))
                elif ly["x"] + min(est, ly["w"] or est) > W + 1 or ly["y"] + lines * fs * 1.2 > H + 1:
                    out.append(_f("text_overflow", p, "el texto se sale del lienzo", x=ly["x"], y=ly["y"]))
                col = _hex(ly.get("color") or ly.get("fill") or "#111111")
                if col and (r := contrast(col, bg)) < 4.5:
                    out.append(_f("low_contrast", p, f"contraste {r}:1 del texto sobre el fondo del lienzo (mínimo 4.5:1)", ratio=r, foreground=col, background=bg))
    tk = art["content"].get("tokens") or {}
    fg = _hex(tk.get("--text") or tk.get("--foreground"))
    bgt = _hex(tk.get("--background") or tk.get("--surface"))
    if fg and bgt and (r := contrast(fg, bgt)) < 4.5:
        out.append(_f("low_contrast", "/tokens", f"contraste de tokens texto/fondo {r}:1 (mínimo 4.5:1)", ratio=r, foreground=fg, background=bgt))
    return out


def check(art: dict, store=None) -> dict:
    """Comprobación determinista de un artefacto. `ok` = sin hallazgos de severidad «error»."""
    t = art["type"]
    fn = {"sheet": _check_sheet, "slides": _check_slides, "design": _check_design}.get(t)
    findings = fn(art) if fn else (_check_docs(art, store) if t == "docs" else [])
    findings = findings[:MAX_FINDINGS]
    for n, f in enumerate(findings, 1):
        f["id"] = f"F{n}"
    errors = sum(1 for f in findings if f["severity"] == "error")
    return {"id": art["id"], "type": t, "revision": art["revision"], "ok": errors == 0, "errors": errors, "warnings": len(findings) - errors, "findings": findings}


def render_text(res: dict) -> str:
    head = f"artifact_check id={res['id']} tipo={res['type']} revisión={res['revision']}: " + ("PASA" if res["ok"] else f"FALLA ({res['errors']} errores, {res['warnings']} avisos)")
    return head + "".join(f"\n- [{f['id']}] {f['severity']} {f['rule']} {f['where']}: {f['message']}" for f in res["findings"][:40])


def preview_png(art: dict, index: int = 0) -> bytes | None:
    """Vista previa APROXIMADA en PNG (diseño con capas: el render real; presentación: tarjeta de la diapositiva). Otros tipos: None."""
    from PIL import Image, ImageDraw
    if art["type"] == "design":
        from app.artifacts.kinds import design_layers as dl
        capas = [b for b in art["content"]["artboards"] if "layers" in b]
        return dl.render_png(capas[min(index, len(capas) - 1)]) if capas else None
    if art["type"] == "slides":
        sl = art["content"]["slides"]
        s = sl[min(max(index, 0), len(sl) - 1)]
        from app.artifacts import slide_view
        if slide_view.themed(art["content"]):
            from app.environments.layers import render_png
            sin = {k: v for k, v in s.items() if k not in ("image", "image_ref")}
            return render_png(slide_view.scenes({**art["content"], "slides": [sin]})[0].board, 0.75)
        th = {"primary": "#3b5bdb", "background": "#ffffff", "text": "#1f2937", **(art["content"].get("theme") or {})}
        im = Image.new("RGB", (960, 540), _hex(th["background"]) or "#ffffff")
        d = ImageDraw.Draw(im)
        d.text((40, 40), str(s.get("title", ""))[:LIM_TITLE], fill=_hex(th["primary"]) or "#3b5bdb")
        y = 100
        for b in (s.get("bullets") or []) + (s.get("left") or []) + (s.get("right") or []):
            d.text((60, y), "• " + str(b)[:LIM_BULLET], fill=_hex(th["text"]) or "#1f2937")
            y += 28
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()
    return None


# ── «Arreglar con IA» con límite de intentos ──
def _state_file(store, aid):
    return store._d(aid) / "check_fix.json"                                                       # noqa: SLF001


def _load_state(store, aid) -> dict:
    try:
        d = json.loads(_state_file(store, aid).read_text(encoding="utf-8"))
        return {"attempts": int(d.get("attempts", 0)), "last": str(d.get("last", ""))}
    except (OSError, ValueError, TypeError):
        return {"attempts": 0, "last": ""}


def _save_state(store, aid, st: dict) -> None:
    from app.data.version_store import atomic_write
    atomic_write(_state_file(store, aid), json.dumps(st).encode("utf-8"))


def begin_fix(store, aid: str, max_attempts: int = MAX_FIX_ATTEMPTS) -> dict:
    """Prepara un intento. Si ya pasa, reinicia el contador. Si se agotaron los intentos, NO ofrece más (lo revisa la persona).
    Devuelve {ok|blocked, attempt, remaining, prompt?}. El agente corrige con `artifact_patch`; aquí no se aplica nada."""
    res = check(store.get(aid), store)
    st = _load_state(store, aid)
    if res["ok"]:
        _save_state(store, aid, {"attempts": 0, "last": ""})
        return {"ok": True, "attempt": 0, "remaining": max_attempts, "findings": res["findings"]}
    if st["attempts"] >= max_attempts:
        return {"blocked": True, "attempt": st["attempts"], "remaining": 0, "findings": res["findings"],
                "reason": f"se agotaron los {max_attempts} intentos automáticos: revisa los hallazgos a mano"}
    st = {"attempts": st["attempts"] + 1, "last": str(res["revision"])}
    _save_state(store, aid, st)
    prompt = (f"Arregla el artefacto {aid} (revisión {res['revision']}). Hallazgos comprobables:\n"
              + "\n".join(f"- {f['rule']} en {f['where']}: {f['message']}" for f in res["findings"][:20])
              + f"\nLee el artefacto, corrígelo con artifact_patch y vuelve a ejecutar artifact_check. Intento {st['attempts']} de {max_attempts}.")
    return {"blocked": False, "attempt": st["attempts"], "remaining": max_attempts - st["attempts"], "findings": res["findings"], "prompt": prompt}


def register_check_tool(reg) -> None:
    from app.execution.tools import Tool, ToolError, _obj, _str
    from app.artifacts.store import ArtifactError

    def _tool(ctx, a):
        from app.artifacts import tools as _t
        s = _t._guard(ctx)                                                                         # noqa: SLF001
        try:
            res = check(s.get(str(a.get("id") or "")), s)
        except ArtifactError as exc:
            raise ToolError(str(exc)) from exc
        return render_text(res)
    reg.register(Tool("artifact_check", "Comprueba un artefacto con reglas verificables (celdas con error, texto que se recorta, diapositivas vacías, contraste, imágenes ausentes). "
                      "Ejecútalo tras crear o cambiar uno y corrige los hallazgos antes de darlo por bueno.", {**_obj({"id": _str("Id")}, ["id"]), "additionalProperties": False}, _tool, read_only=True, category="artifact"))
