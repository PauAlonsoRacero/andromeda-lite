"""utility_ops.py — de la respuesta de una utilidad de IA a un parche YA VALIDADO («Vista previa» + «Aplicar en 1 clic», 1.2).

El modelo no escribe parches: recibe textos numerados y devuelve textos numerados (o una fórmula, una consulta, una página). Aquí se
decide en qué parte del artefacto va cada uno, se construyen operaciones del contrato (`contract.py`) y se ensayan en seco. Lo que no
encaja se descarta y se cuenta; nada se recorta ni se inventa. No se guarda nada: aplicar es cosa de la persona.

`plan` prepara la petición; `build` lee la respuesta. Las utilidades que solo explican (esquema, explicación, pruebas) no tienen plan."""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field

from app.artifacts import contract
from app.artifacts.env_llm import MAX_CHARS, EnvLLMError
from app.environments.color import contrast

MAX_UNITS = 200
TOKENS_MIN, TOKENS_MAX = 1024, 4096
TITLES = {                                              # encabezados que se insertan, en el idioma de la interfaz
    "es": ("Resumen", "Tareas y decisiones", "Revisión", "Ideas que faltan"), "en": ("Summary", "Tasks and decisions", "Review", "Missing ideas"),
    "ca": ("Resum", "Tasques i decisions", "Revisió", "Idees que falten"), "de": ("Zusammenfassung", "Aufgaben und Entscheidungen", "Prüfung", "Fehlende Ideen"),
    "fr": ("Résumé", "Tâches et décisions", "Révision", "Idées manquantes"), "zh": ("摘要", "任务与决定", "检查", "缺少的想法"),
}


@dataclass
class Unit:
    text: str                                           # lo que lee el modelo
    before: str                                         # lo que hay hoy en el sitio donde irá la respuesta
    where: str                                          # etiqueta para la vista previa
    limit: int                                          # caracteres que admite el destino
    put: object                                         # texto nuevo → lista de operaciones


@dataclass
class Plan:
    kind: str
    utility: str
    ask: str                                            # instrucción con el formato de salida
    body: str                                           # DATOS (van delimitados)
    units: list[Unit] = field(default_factory=list)
    mode: str = "units"
    extra: dict = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return max(TOKENS_MIN, min(TOKENS_MAX, len(self.body) // 2))


_NUMS = "Cada texto va numerado como [n]. Devuelve SOLO los textos nuevos con el mismo número, uno detrás de otro, con la forma «[n] texto». Sin comentarios."


# ── unidades de texto por entorno ─────────────────────────────────────────────────────────────────────────────────
def _put(path: str):
    return lambda v: [{"op": "add", "path": path, "value": v}]


def _set(path: str):
    return lambda v: [{"op": "set", "path": path, "value": v}]


def _docs_units(c: dict, target: dict | None) -> list[Unit]:
    out = []
    for i, b in enumerate(c["blocks"]):
        if target and target.get("kind") == "block" and b.get("id") != target.get("block"):
            continue
        if b["type"] in ("heading", "paragraph") and str(b.get("text") or "").strip():
            t, a, z = b["text"], 0, len(b["text"])
            if target and target.get("end", 0) > target.get("start", 0):
                a, z = target["start"], target["end"]
            pre, post = t[:a], t[z:]
            out.append(Unit(t[a:z], t[a:z], f"{i + 1}", 4000 - len(pre) - len(post),
                            lambda v, i=i, pre=pre, post=post: [{"op": "set", "path": f"/blocks/{i}/text", "value": pre + v + post}]))
        elif b["type"] == "list":
            for j, it in enumerate(b.get("items") or []):
                if isinstance(it, str) and it.strip():
                    out.append(Unit(it, it, f"{i + 1}.{j + 1}", 4000, _set(f"/blocks/{i}/items/{j}")))
        elif b["type"] == "table":
            for r, row in enumerate([b.get("header") or [], *(b.get("rows") or [])]):
                base = f"/blocks/{i}/header" if r == 0 else f"/blocks/{i}/rows/{r - 1}"
                out += [Unit(x, x, f"{i + 1} · {r + 1}.{j + 1}", 2000, _set(f"{base}/{j}")) for j, x in enumerate(row)
                        if isinstance(x, str) and re.search(r"[^\W\d_]{3}", x)]
    return out


def _slide_text(s: dict) -> str:
    partes = [s.get("title"), s.get("subtitle"), *(s.get("bullets") or []), s.get("left_title"), *(s.get("left") or []), s.get("right_title"), *(s.get("right") or []), s.get("quote"),
              *(f"{q['title']}: {q['text']}" if q.get("text") else q["title"] for q in s.get("cards") or []),
              *(f"{k['value']} {k['label']} {k.get('delta', '')}".strip() for k in s.get("kpis") or []), *(": ".join(t for t in (p.get("when"), p["title"], p.get("text")) if t) for p in s.get("steps") or [])]
    if isinstance(s.get("table"), dict):
        partes += [" | ".join(map(str, r)) for r in [s["table"].get("header") or [], *(s["table"].get("rows") or [])]]
    if isinstance(s.get("chart"), dict):
        partes.append(json.dumps(s["chart"], ensure_ascii=False)[:600])
    return " / ".join(str(p) for p in partes if p)


def _slides_units(c: dict, utility: str, target: dict | None) -> list[Unit]:
    out = []
    for i, s in enumerate(c["slides"]):
        if target and target.get("kind") == "slide_field" and target.get("slide") != i:
            continue
        w = f"{i + 1}"
        if utility == "notes":
            out.append(Unit(_slide_text(s), str(s.get("notes") or ""), w, 2000, _put(f"/slides/{i}/notes")))
        elif utility == "titles":
            out.append(Unit(_slide_text(s), s["title"], w, 120, _set(f"/slides/{i}/title")))
        else:
            for k, n in (("title", 120), ("subtitle", 200), ("quote", 300), ("notes", 2000)):
                if s.get(k):
                    out.append(Unit(s[k], s[k], f"{w} · {k}", n, _set(f"/slides/{i}/{k}")))
            for k, n in (("bullets", 160), ("left", 140), ("right", 140)):
                out += [Unit(x, x, f"{w} · {k} {j + 1}", n, _set(f"/slides/{i}/{k}/{j}")) for j, x in enumerate(s.get(k) or [])]
    return out


def _design_units(c: dict, utility: str) -> list[Unit]:
    from lxml import etree

    from app.artifacts.kinds import design as D
    out = []
    for i, b in enumerate(c["artboards"]):
        if "layers" in b:
            for k, ly in enumerate(b["layers"]):
                base = f"/artboards/{i}/layers/{k}"
                if utility == "alt" and ly["type"] == "image":
                    out.append(Unit(f"imagen «{ly.get('name') or ly['id']}» junto a: {_near(b, ly)}", ly.get("name", ""), ly["id"], 60, _put(base + "/name")))
                elif utility != "alt" and ly["type"] == "text" and str(ly.get("text") or "").strip():
                    out.append(Unit(ly["text"], ly["text"], ly["id"], 5000, _set(base + "/text")))
            continue
        root = D._parse(b["source"], b["kind"])

        def baja(el, path, b=b, root=root):
            hijos = [x for x in el if isinstance(x.tag, str)]
            tag = etree.QName(el).localname.lower()
            def op(changes, b=b, path=path):
                return [{"op": "edit_element", "artboard": b["id"], "path": list(path), "changes": changes}]
            if utility == "alt" and tag in ("img", "image"):
                attr = "alt" if tag == "img" else "aria-label"
                cerca = " ".join(" ".join(root.itertext()).split())[:200]
                out.append(Unit(f"imagen ({el.get(attr) or 'sin texto'}) en un diseño que dice: {cerca}", el.get(attr) or "", "/".join(map(str, path)), 300,
                                lambda v, op=op, attr=attr: op({"attrs": {attr: v}})))
            elif utility != "alt" and not hijos and str(el.text or "").strip() and path:
                out.append(Unit(el.text.strip(), el.text.strip(), "/".join(map(str, path)), 2000, lambda v, op=op: op({"text": v})))
            for n, h in enumerate(hijos):
                baja(h, [*path, n])
        baja(root, [])
    return out


def _near(board: dict, ly: dict) -> str:
    return " · ".join(str(x.get("text"))[:80] for x in board["layers"] if x.get("type") == "text")[:300] or board.get("name", "")


# ── accesibilidad del diseño: arreglos calculados, no opinados ────────────────────────────────────────────────────
def a11y_fixes(c: dict) -> list[tuple[dict, dict]]:
    """[(operación, vista previa)] para textos con contraste menor de 4,5:1 (3:1 si es grande) o de menos de 12 px, según lo que tienen debajo."""
    out = []
    for b in c["artboards"]:
        for k, ly in enumerate(b.get("layers") or []):
            if ly["type"] != "text" or not str(ly.get("text") or "").strip():
                continue
            fondo = b.get("background") or "#ffffff"
            cx, cy = ly["x"] + ly["w"] / 2, ly["y"] + ly["h"] / 2
            for d in b["layers"][:k]:
                if d["x"] <= cx <= d["x"] + d["w"] and d["y"] <= cy <= d["y"] + d["h"]:
                    if d["type"] == "image":
                        fondo = None                    # sobre una foto no se puede calcular
                    elif d["type"] in ("rect", "ellipse") and d.get("fill", "none") != "none" and d.get("opacity", 1) == 1:
                        fondo = d["fill"]
            if fondo == "none":
                fondo = "#ffffff"
            st, tam, col = {}, ly.get("fontSize", 32), ly.get("color") or "#000000"
            if tam < 12:
                st["fontSize"] = 12
            grande = tam >= 24 or (tam >= 19 and ly.get("fontWeight") == "bold")
            antes = after = None
            if fondo and col != "none" and contrast(col, fondo) < (3 if grande else 4.5):
                st["color"] = max(("#212529", "#ffffff"), key=lambda x: contrast(x, fondo))
                antes, after = contrast(col, fondo), contrast(st["color"], fondo)
            if st:
                prev = [f"{col} {antes:.1f}:1 → {st['color']} {after:.1f}:1"] if antes else []
                prev += [f"{tam} px → 12 px"] if "fontSize" in st else []
                out.append(({"op": "update_style", "artboard": b["id"], "ids": [ly["id"]], "style": st},
                            {"where": ly["text"][:60], "before": "", "after": " · ".join(prev)}))
    return out


# ── plan ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def plan(kind: str, utility: str, content: dict, *, target: dict | None = None, instruction: str = "", sample: dict | None = None) -> Plan | None:
    """La petición estructurada de una utilidad aplicable; None si esa utilidad solo devuelve texto."""
    u = utility
    if kind == "docs" and u in ("improve", "translate_en", "custom"):
        que = {"improve": "Reescribe cada texto con mejor claridad y tono profesional, sin cambiar datos, nombres ni cifras y en su mismo idioma.",
               "translate_en": "Traduce cada texto al inglés.", "custom": instruction}[u]
        return _con_unidades(kind, u, que + " Conserva las marcas **negrita**, *cursiva*, `código` y [enlace](url).", _docs_units(content, target))
    if kind == "docs" and u in ("summary", "actions"):
        que = ("Resume el documento en 5 puntos clave." if u == "summary" else
               "Extrae las tareas y decisiones del documento: responsable (si aparece), tarea y fecha (si aparece). No inventes ninguna.")
        return Plan(kind, u, que + " Devuelve solo la lista: una línea por punto que empiece por «- ». En el idioma del documento.",
                    "\n".join(x.text for x in _docs_units(content, None)), mode="list")
    if kind == "slides" and u in ("notes", "titles", "custom"):
        que = {"notes": "Escribe notas del orador (3-4 frases, en el idioma de la diapositiva) para cada diapositiva numerada.",
               "titles": "Escribe un título más claro y corto (máximo 80 caracteres, en el mismo idioma) para cada diapositiva numerada.", "custom": instruction}[u]
        return _con_unidades(kind, u, que, _slides_units(content, u, target))
    if kind == "design" and u in ("copy", "alt", "custom"):
        que = {"copy": "Mejora cada texto del diseño para que sea claro y corto, sin cambiar datos ni cifras y en su mismo idioma.",
               "alt": "Escribe para cada imagen numerada un texto alternativo breve (máximo 60 caracteres). Si no se sabe qué muestra, describe su función.",
               "custom": instruction}[u]
        return _con_unidades(kind, u, que, _design_units(content, u))
    if kind == "whiteboard" and u in ("group", "summary", "gaps", "custom"):
        notas = [n for n in content["nodes"] if str(n.get("text") or "").strip()]
        cuerpo = "\n".join(f"[{i}] {n['text']}" for i, n in enumerate(notas, 1))
        if u == "custom":
            return _con_unidades(kind, u, instruction, [Unit(n["text"], n["text"], n["id"], 2000, _set(f"/nodes/{content['nodes'].index(n)}/text")) for n in notas])
        if u == "group":
            return Plan(kind, u, "Agrupa las notas numeradas por temas (de 2 a 6 grupos, cada nota en uno solo). Una línea por grupo con la forma «Título: 1, 4, 5». Nada más.",
                        cuerpo, mode="groups", extra={"ids": [n["id"] for n in notas]})
        que = ("Resume la pizarra en 5 puntos y las siguientes acciones." if u == "summary" else "Señala hasta 6 ideas que faltan o contradicciones entre las notas.")
        return Plan(kind, u, que + " Una línea por punto que empiece por «- ».", cuerpo, mode="list")
    if kind == "sheet" and u == "formula" and target:
        return Plan(kind, u, f"Escribe UNA fórmula de hoja de cálculo para la celda {target['range'].split(':')[0]} que calcule lo que pide su fila o columna"
                             f"{': ' + instruction if instruction else ''}. Funciones en inglés y coma como separador. Primera línea: la fórmula, que empieza por «=». "
                             "Segunda línea: una frase que la explique.", _grid(content, target), mode="formula", extra={"target": target})
    if kind == "sheet" and u == "check":
        return Plan(kind, u, "Revisa los datos: valores atípicos, vacíos, tipos mezclados y posibles errores de fórmula. Una línea por problema que empiece por «- » e "
                             "indique la celda. Si no hay problemas, dilo en una línea.", _grid(content, None), mode="list")
    if kind == "data" and u == "charts" and sample:
        cols = " | ".join(map(str, sample["columns"]))
        filas = "\n".join(" | ".join("" if v is None else str(v)[:80] for v in r) for r in sample["data"][:5])
        return Plan(kind, u, "Propón 3 gráficos útiles sobre la tabla `data`. Una línea por gráfico con la forma «tipo ; título ; consulta», donde tipo es bar, line, pie, table o "
                             "stat y consulta es un SELECT de DuckDB que devuelve primero la etiqueta y después el número. Nada más.", f"{cols}\n{filas}", mode="charts")
    if kind == "page" and u in ("improve", "custom"):
        return Plan(kind, u, ("Mejora la usabilidad y la accesibilidad de la página sin cambiar lo que hace." if u == "improve" else instruction) +
                    " Devuelve la página COMPLETA dentro de ```html ... ```, sin explicación. Sin recursos externos." + (_PREGUNTA if u == "custom" else ""), content["html"], mode="html")
    return None


_PREGUNTA = " Si la instrucción es una pregunta y no un cambio, contéstala en texto normal, sin números."


def _con_unidades(kind, u, que, units) -> Plan | None:
    """Hasta donde cabe en una pasada; lo que queda fuera se cuenta (`left`) y se dice, no se recorta en silencio."""
    caben, total = [], 0
    for x in units[:MAX_UNITS]:
        total += len(x.text) + 7
        if total > MAX_CHARS and caben:
            break
        caben.append(x)
    if not caben:
        return None
    return Plan(kind, u, f"{que} {_NUMS}{_PREGUNTA if u == 'custom' else ''}", "\n".join(f"[{i}] {x.text}" for i, x in enumerate(caben, 1)), caben,
                extra={"left": len(units) - len(caben)})


def _grid(content: dict, target: dict | None) -> str:
    """La hoja como texto con coordenadas y fórmulas (no el JSON): los modelos pequeños aciertan mucho más la celda."""
    from app.artifacts import sheet_engine as E
    sheets = E.sheets_of(content)
    name = (target or {}).get("sheet")
    out = []
    for s in sheets:
        if name and s["name"] != name:
            continue
        out.append(f"Pestaña {s['name']}")
        out += [f"{E.col_name(c)}{r + 1}={v}" for r, row in enumerate(s["rows"]) for c, v in enumerate(row) if v not in (None, "")]
    return "\n".join(out)


def messages(p: Plan) -> list[dict]:
    from app.artifacts import env_llm as L
    if len(p.body) > MAX_CHARS and p.mode in ("html", "units"):
        raise EnvLLMError(f"demasiado texto para una sola pasada (máx. {MAX_CHARS} caracteres): selecciona una parte")
    return [{"role": "system", "content": L._system()}, {"role": "user", "content": f"{p.ask}\nTipo de artefacto: {p.kind}\n{L._data_block(p.body[:MAX_CHARS])}"}]


# ── respuesta → parche ────────────────────────────────────────────────────────────────────────────────────────────
_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+(.*\S)\s*$")
_UNIT = re.compile(r"^\s*\**\[(\d{1,3})\]\**[ \t:.-]*", re.M)


def _numbered(text: str, truncated: bool) -> dict[int, str]:
    ms = list(_UNIT.finditer(text))
    out: dict[int, str] = {}
    for k, m in enumerate(ms):
        if truncated and k == len(ms) - 1:
            break                                       # la última puede estar a medias: no se usa
        v = text[m.end():ms[k + 1].start() if k + 1 < len(ms) else len(text)].strip()
        out.setdefault(int(m.group(1)), v)
    return out


def _items(text: str, truncated: bool) -> list[str]:
    lineas = [m.group(1) for ln in text.splitlines() if (m := _ITEM.match(ln))]
    if truncated:
        lineas = lineas[:-1]
    return [re.sub(r"\*\*(.+?)\*\*", r"\1", x) for x in lineas]


def _cifras(t: str) -> list[str]:
    return sorted(re.sub(r"[.,](?=\D|$)", "", x) for x in re.findall(r"\d[\d.,]*", t))


def build(p: Plan, content: dict, text: str, **kw) -> dict:
    """Propuesta aplicable (ver `_build`) más `left`: textos que no cupieron en esta pasada."""
    return {**_build(p, content, text, **kw), "left": p.extra.get("left", 0)}


def _build(p: Plan, content: dict, text: str, *, truncated: bool = False, lang: str = "es", check_sql=None) -> dict:
    """{ops, preview:[{where,before,after}], skipped, reason?}. `ops` vacío = no hay nada aplicable y `reason` dice por qué."""
    ops: list[dict] = []
    prev: list[dict] = []
    skipped = 0
    tit = TITLES.get(lang[:2], TITLES["en"])
    if p.mode == "units":
        nuevos = _numbered(text, truncated)
        if not nuevos and p.utility != "custom" and len(p.units) == 1 and text.strip() and not truncated:
            nuevos = {1: text.strip()}                  # con un solo texto muchos modelos omiten el número
        for i, x in enumerate(p.units, 1):
            v = nuevos.get(i, "").strip()
            if len(v) > 1 and v[0] + v[-1] in ('""', "«»", "“”") and x.before[:1] != v[0]:
                v = v[1:-1].strip()
            if not v or v == x.before:
                continue
            if len(v) > x.limit or (p.utility in ("improve", "copy") and _cifras(v) != _cifras(x.before)) or ("\n" in v and "\n" not in x.before and p.utility != "notes"):
                skipped += 1                            # no cabe, cambia una cifra o parte un texto de una línea: no se propone
                continue
            ops += x.put(v)
            prev.append({"where": x.where, "before": x.before, "after": v})
    elif p.mode == "list":
        ops, prev = _list_ops(p, content, _items(text, truncated), tit)
    elif p.mode == "groups":
        ops, prev = _group_ops(p, content, text)
    elif p.mode == "formula":
        ops, prev = _formula_ops(p, content, text)
    elif p.mode == "charts":
        ops, prev, skipped = _chart_ops(content, text, check_sql)
    elif p.mode == "html":
        m = re.search(r"```(?:html)?\s*\n(.*?)```", text, re.S | re.I)
        html = (m.group(1) if m else text).strip()
        if not truncated and html.startswith("<") and html.endswith(">") and html != content["html"].strip():
            ops, prev = [{"op": "set_html", "html": html}], [{"where": "HTML", "before": content["html"], "after": html}]
    if not ops:
        return {"ops": [], "preview": [], "skipped": skipped, "reason": "truncated" if truncated else "unusable" if skipped or p.mode != "units" else "no_change"}
    return _ensayo(p.kind, content, ops, prev, skipped)


def _ensayo(kind: str, content: dict, ops: list[dict], prev: list[dict], skipped: int) -> dict:
    """Lo que se ofrece ya está probado contra el contenido actual. Si el conjunto falla, se queda con las partes que valen por separado."""
    try:
        contract.dry_run(kind, content, ops)
        return {"ops": ops, "preview": prev, "skipped": skipped}
    except ValueError as exc:
        if len(prev) != len(ops) or len(ops) == 1:
            return {"ops": [], "preview": [], "skipped": skipped + 1, "reason": "invalid", "detail": str(exc)[:240]}
    ok_ops, ok_prev, work = [], [], copy.deepcopy(content)
    for o, v in zip(ops, prev, strict=True):
        try:
            work = contract.dry_run(kind, work, [o])
        except ValueError:
            skipped += 1
            continue
        ok_ops.append(o)
        ok_prev.append(v)
    return {"ops": ok_ops, "preview": ok_prev, "skipped": skipped, **({} if ok_ops else {"reason": "invalid"})}


def _list_ops(p: Plan, content: dict, items: list[str], tit) -> tuple[list[dict], list[dict]]:
    if not items:
        return [], []
    if p.kind == "docs":
        al_final = p.utility == "actions"
        head = {"type": "heading", "level": 1, "text": tit[1 if al_final else 0]}
        n = len(content["blocks"]) if al_final else 0
        lista = [x[:4000] for x in items[:200]]
        return ([{"op": "insert_block", "index": n, "block": head}, {"op": "insert_block", "index": n + 1, "block": {"type": "list", "items": lista}}],
                [{"where": head["text"], "before": "", "after": "\n".join("• " + x for x in lista)}])
    if p.kind == "sheet":
        from app.artifacts import sheet_engine as E
        usados = {s["name"].casefold() for s in E.sheets_of(content)}
        nombre, k = tit[2], 2
        while nombre.casefold() in usados:
            nombre, k = f"{tit[2]} {k}", k + 1
        filas = [[tit[2]], *[["'" + x if x.startswith("=") else x] for x in items[:200]]]
        return [{"op": "sheet_add", "name": nombre, "columns": 1, "rows": filas}], [{"where": nombre, "before": "", "after": "\n".join(items[:200])}]
    x0 = max((n["x"] + n["w"] for n in content["nodes"]), default=0) + 60
    y0 = min((n["y"] for n in content["nodes"]), default=40)
    if p.utility == "gaps":
        return ([{"op": "add_node", "node": {"text": t[:2000], "x": x0, "y": y0 + i * 110, "w": 240, "h": 90, "color": "#ffe3e3"}} for i, t in enumerate(items[:6])],
                [{"where": tit[3], "before": "", "after": t} for t in items[:6]])
    cuerpo = tit[0] + "\n" + "\n".join("• " + x for x in items)
    return [{"op": "add_node", "node": {"text": cuerpo, "x": x0, "y": y0, "w": 340, "h": min(5000, 40 + 24 * len(cuerpo.splitlines()) * 2), "color": "#d3f9d8"}}], [
        {"where": tit[0], "before": "", "after": cuerpo}]


def _group_ops(p: Plan, content: dict, text: str) -> tuple[list[dict], list[dict]]:
    ids, vistos, ops, prev = p.extra["ids"], set(), [], []
    texto = {n["id"]: n.get("text", "") for n in content["nodes"]}
    for ln in text.splitlines():
        m = re.match(r"^\s*(?:[-*•]\s*)?(.{1,80}?)\s*:\s*((?:\[?\d{1,3}\]?[\s,;y&]*)+)\.?\s*$", ln)
        if not m:
            continue
        mios = [ids[int(x) - 1] for x in re.findall(r"\d+", m.group(2)) if 0 < int(x) <= len(ids) and ids[int(x) - 1] not in vistos]
        mios = list(dict.fromkeys(mios))
        if mios:
            vistos.update(mios)
            label = m.group(1).strip("* #")
            ops.append({"op": "group", "ids": mios, "label": label})
            prev.append({"where": label, "before": "", "after": "\n".join("• " + texto[x][:120] for x in mios)})
    if ops:                                             # un grupo anterior que se queda sin notas no se deja colgando
        quedan = {n.get("group") for n in content["nodes"] if n["id"] not in vistos}
        ops += [{"op": "remove", "path": f"/groups/{i}"} for i in reversed(range(len(content["groups"]))) if content["groups"][i].get("id") not in quedan]
    return ops, prev


def _formula_ops(p: Plan, content: dict, text: str) -> tuple[list[dict], list[dict]]:
    from app.artifacts import sheet_engine as E
    m = re.search(r"=[^\n`]+", text)
    if not m:
        return [], []
    f, t = m.group(0).strip().rstrip("."), p.extra["target"]
    celda = t["range"].split(":")[0]
    hojas = E.sheets_of(content)
    name = t.get("sheet") or hojas[0]["name"]
    hoja = next(s for s in hojas if s["name"] == name)
    r, c = int(celda[1:]) - 1, ord(celda[0]) - 65
    ref = f"{E.quote_sheet(name)}!{celda}" if E.is_v2(content) else celda
    op = {"op": "set_formula", "ref": ref, "formula": f}
    try:
        libro = E.evaluate_book(contract.dry_run("sheet", content, [op]))
    except ValueError:
        return [], []
    valor = next(s for s in libro["sheets"] if s["name"] == name)["values"][r][c]
    if isinstance(valor, str) and valor.startswith("#"):
        return [], []                                   # circular o con error: no se ofrece una fórmula que ya sale mal
    antes = hoja["rows"][r][c] if r < len(hoja["rows"]) and c < len(hoja["rows"][r]) else ""
    return [op], [{"where": celda, "before": "" if antes is None else str(antes), "after": f"{f}  → {valor}"}]


def _chart_ops(content: dict, text: str, check_sql) -> tuple[list[dict], list[dict], int]:
    from app.artifacts.env_llm import extract_sql
    from app.artifacts.kinds.data import KINDS, MAX_WIDGETS
    ops, prev, malos = [], [], 0
    for ln in text.splitlines():
        partes = [x.strip(" `*") for x in re.split(r"\s*[;|]\s*", re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln), maxsplit=2)]
        if len(partes) != 3 or partes[0].lower() not in KINDS:
            continue
        if len(content["widgets"]) + len(ops) >= MAX_WIDGETS:
            break
        try:
            sql = extract_sql(partes[2])
            if check_sql is not None:
                check_sql(sql)
        except ValueError:                              # incluye ToolError de la consulta: no se ofrece un gráfico que no carga
            malos += 1
            continue
        ops.append({"op": "add_widget", "widget": {"kind": partes[0].lower(), "title": partes[1][:120], "sql": sql}})
        prev.append({"where": partes[1][:120], "before": "", "after": f"{partes[0].lower()} · {sql}"})
    return ops, prev, malos
