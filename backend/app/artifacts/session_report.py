"""session_report.py — ART2-029: informe de una sesión de Code como artefacto `page` local, armado SOLO con datos verificables.

Entrada: los cambios REALES de un punto de control (`VersionStore.changes` + `diff`) y sus eventos (`checkpoints`). Cada archivo lleva su op, la
herramienta que lo cambió, líneas +/− CONTADAS del diff real y el sha256 del diff mostrado. Todo texto va escapado; la página se valida con las
reglas del tipo `page` (sin red, sin escritura): su único control es «Exportar como texto» (descarga mediada, `text/markdown`).
Se actualiza EN EL SITIO (misma id) con un parche normal.
"""
from __future__ import annotations

import hashlib
import json
from html import escape

from app.artifacts import page_kind as pk

MAX_FILES = 40
MAX_DIFF_SHOWN = 12_000
MAX_TOTAL = 700_000          # tope del HTML mostrado; el máximo del tipo page es 1 MB
_SCRIPT = ("<script>(function(){var b=document.getElementById('exp');if(!b)return;b.addEventListener('click',function(){"
           "var t=JSON.parse(document.getElementById('md').textContent);Andromeda.download('informe-sesion.md',t)})})()</script>")


def _js(text: str) -> str:
    return json.dumps(text).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _counts(diff: str) -> tuple[int, int]:
    add = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    dele = sum(1 for l in diff.splitlines() if l.startswith("-") and not l.startswith("---"))
    return add, dele


def collect(vstore, cp: int) -> dict:
    """Lee (solo lectura) los cambios reales de un punto de control: el último cambio de cada ruta manda, el diff abarca el turno entero."""
    rows = vstore.changes(cp)
    first, last = {}, {}
    for r in rows:
        k = vstore.key(r["path"])
        first.setdefault(k, r)
        last[k] = r
    files = []
    for k, f in first.items():
        l = last[k]
        d = vstore.diff(f["before"], l["after"])
        a, dl = _counts(d)
        files.append({"path": l["path"], "op": f["op"] if f["op"] == "create" else l["op"], "tool": l["tool"], "diff": d, "added": a, "deleted": dl})
    meta = next((c for c in vstore.checkpoints() if c["id"] == cp), {})
    return {"cp": cp, "label": meta.get("label") or "", "turn": meta.get("turn") or "", "files": files}


def to_markdown(data: dict) -> str:
    out = [f"# Informe de sesión (punto {data['cp']})", ""]
    for f in data["files"]:
        out += [f"## {f['path']} ({f['op']}, +{f['added']} −{f['deleted']}, {f['tool']})", "", "```diff", f["diff"][:MAX_DIFF_SHOWN].rstrip(), "```", ""]
    return "\n".join(out)


def build_content(data: dict) -> dict:
    """Contenido `page` del informe. Lanza PageError si, por algún motivo, no pasara la validación (falla cerrado)."""
    files = data["files"][:MAX_FILES]
    tot_a, tot_d = sum(f["added"] for f in files), sum(f["deleted"] for f in files)
    parts = [f"<main><h1>Informe de sesión · punto {int(data['cp'])}</h1>",
             f"<p>{escape(str(data.get('label') or data.get('turn') or ''))}</p>",
             f"<p data-total=\"1\"><strong>{len(files)}</strong> archivos · <strong>+{tot_a}</strong> / <strong>−{tot_d}</strong> líneas"
             + (f" · se omiten {len(data['files']) - MAX_FILES}" if len(data["files"]) > MAX_FILES else "") + "</p>",
             "<button id=\"exp\" type=\"button\">Exportar como texto</button>",
             "<table><thead><tr><th>Archivo</th><th>Operación</th><th>Herramienta</th><th>+</th><th>−</th><th>sha256 del diff</th></tr></thead><tbody>"]
    for f in files:
        parts.append(f"<tr><td>{escape(f['path'])}</td><td>{escape(f['op'])}</td><td>{escape(f['tool'])}</td><td>{f['added']}</td><td>{f['deleted']}</td>"
                     f"<td><code>{hashlib.sha256(f['diff'].encode('utf-8')).hexdigest()[:16]}</code></td></tr>")
    parts.append("</tbody></table>")
    md_text = to_markdown(data)[:100_000]
    md = _js(md_text)
    while len(md) > 200_000:                                                  # `<` y `&` se expanden al escaparse: se acorta el texto exportable
        md_text = md_text[:len(md_text) // 2]
        md = _js(md_text)
    used = sum(len(p) for p in parts) + len(md) + 2_000
    for f in files:
        shown = f["diff"][:MAX_DIFF_SHOWN]
        lines = []
        for l in shown.splitlines():
            cls = "add" if l.startswith("+") and not l.startswith("+++") else ("del" if l.startswith("-") and not l.startswith("---") else "ctx")
            lines.append(f'<span class="{cls}">{escape(l)}</span>')
        block = (f"<section><h2>{escape(f['path'])}</h2><pre>" + "\n".join(lines) + "</pre>"
                 + ("<p>… diff recortado en pantalla; el archivo completo está en la revisión de Code.</p>" if len(f["diff"]) > MAX_DIFF_SHOWN else "") + "</section>")
        if used + len(block) > MAX_TOTAL:
            parts.append("<p>… el informe se recorta aquí por tamaño; revisa el resto en el panel de cambios.</p>")
            break
        used += len(block)
        parts.append(block)
    parts.append(f'<script type="application/json" id="md">{md}</script>{_SCRIPT}</main>')
    parts.insert(0, "<style>.add{color:#1a7f37;display:block}.del{color:#b42318;display:block}.ctx{display:block}pre{overflow:auto}table{border-collapse:collapse}td,th{border:1px solid #888;padding:2px 6px}</style>")
    content = {"html": "".join(parts), "libs": ["andromeda-page"], "downloads": [{"name": "informe-sesion.md", "mime": "text/markdown"}]}
    return pk.validate_content(content)


def publish(store, data: dict, artifact_id: str | None = None, title: str = "Informe de sesión") -> dict:
    """Crea el artefacto o lo ACTUALIZA EN EL SITIO (misma id, revisión +1)."""
    content = build_content(data)
    if artifact_id:
        art = store.get(artifact_id)
        if art["type"] != "page":
            raise ValueError("solo se actualiza un artefacto de tipo page")
        return store.patch(artifact_id, art["revision"], [{"op": "set", "path": "/html", "value": content["html"]},
                                                          {"op": "set", "path": "/downloads", "value": content["downloads"]}], actor="agent")
    return store.create("page", title, content, actor="agent")
