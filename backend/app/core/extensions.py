"""core/extensions.py — conformidad y actualización de extensiones (P77).

Reutiliza `skills.importer` (skills sueltas) y `packages` (paquetes). Aquí solo: diagnóstico UNIFICADO por versión y
componente — compatible | adaptable | no soportado | bloqueado — con explicación y componentes afectados, sin presentar nunca
una compatibilidad parcial como éxito; y la lista de lo REALMENTE cargado (instalado ≠ autorizado ≠ activo).
No hay ejecuciones implícitas: ninguna función de este módulo ejecuta nada del paquete.
"""
from __future__ import annotations


def diagnose(info: dict) -> dict:
    """`info` = salida de packages.validate_package / skills.importer.inspect (campos opcionales)."""
    blocked = list(info.get("blocked") or [])
    errors = list(info.get("errors") or [])
    unsupported = list(info.get("unsupported") or [])
    tools = list(info.get("requested_tools") or [])
    if blocked:
        comp, why = "bloqueado", "; ".join(blocked)
    elif errors:
        comp, why = "no soportado", "; ".join(errors[:5])
    elif unsupported or tools:
        comp = "adaptable"
        why = (f"componentes sin soporte: {', '.join(unsupported)}" if unsupported else "") + \
              (f"{'; ' if unsupported else ''}herramientas pedidas (son solicitudes, no permisos): {', '.join(tools)}" if tools else "")
    else:
        comp, why = "compatible", "todos los componentes declarados tienen soporte"
    return {"compatibility": comp, "format": info.get("format"), "version": info.get("version") or (info.get("manifest") or {}).get("version"),
            "affected": unsupported + blocked, "needs_authorization": bool(tools) or comp == "adaptable",
            "summary": f"{comp}: {why}" + (" — se instalará SOLO lo soportado; el resto queda desactivado" if comp == "adaptable" else "")}


def loaded(store, project_id: str | None = None) -> list[dict]:
    """Lo que de verdad está cargado para ese proyecto: activo Y autorizado con el digest actual."""
    out = []
    for name in store.active_for(project_id):
        p = store.get(name)
        if not p or not p.get("authorized") or p["authorized"].get("digest") != p["digest"]:
            continue
        comps = {k: [c if isinstance(c, str) else c.get("name", "?") for c in v]
                 for k, v in ((p.get("manifest") or {}).get("components") or {}).items()}
        if not comps:
            comps = {"skills": sorted(f[len("skills/"):].split("/")[0] for f in (p.get("files") or []) if f.startswith("skills/") and f.endswith("SKILL.md"))}
        out.append({"name": name, "version": p["version"], "digest": p["digest"][:12], "components": comps})
    return out
