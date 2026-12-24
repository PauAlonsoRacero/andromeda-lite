"""offline_diag.py — diagnóstico UNIFICADO de funciones no disponibles sin red (AND-31).

Con el modo «Sin red» activo (`netpolicy.policy.offline()`), `report()` devuelve en un solo sitio: qué funciones no están disponibles y
por qué, qué sigue funcionando en local, y los intentos de salida que la política ya rechazó (del registro de `netpolicy`, sin URLs
completas ni secretos: solo propósito y host). Solo LEE la política; no abre conexiones ni cambia ajustes.
Límite honesto: describe lo que Andromeda hace por su cuenta; no ve los sockets de librerías de terceros ni de subprocesos.
"""
from __future__ import annotations

# (id estable, propósito que registra `netpolicy.guard`, qué deja de funcionar, alternativa local)
_NEEDS_NETWORK: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("web_search", ("búsqueda web",), "Búsqueda web", "Usa los documentos y la memoria locales."),
    ("fetch_url", ("fetch_url",), "Lectura de páginas por URL", "Pega el texto o guarda el archivo en el proyecto."),
    ("cloud_models", ("cloud",), "Modelos en la nube (proveedores externos)", "Usa el modelo local de Ollama."),
    ("model_download", ("descarga de modelos",), "Descarga de modelos nuevos", "Usa los modelos ya instalados."),
    ("updates", ("actualizaciones",), "Comprobación de actualizaciones", "Actualiza manualmente cuando haya red."),
    ("remote_mcp", ("mcp remoto",), "Servidores MCP remotos", "Los servidores MCP locales (stdio) siguen disponibles."),
    ("messaging", ("telegram", "correo"), "Telegram y correo", "Disponible al recuperar la red."),
    ("telemetry_export", ("otlp",), "Exportación de trazas externas", "Las trazas locales se siguen guardando."),
    ("voice_install", ("voz",), "Instalación de voces", "Usa las voces ya instaladas."),
)
STILL_WORKS = ("Chat y agente con el modelo local (Ollama en este equipo)", "Memoria, documentos y proyectos locales",
               "Edición y ejecución local de herramientas permitidas")


def unavailable_offline(pol=None) -> list[dict]:
    """Funciones no disponibles AHORA. Lista vacía si el modo «Sin red» no está activo."""
    if pol is None:
        from app.security.netpolicy import policy as pol
    if not pol.offline():
        return []
    return [{"id": i, "label": lbl, "reason": "Modo «Sin red» activo: Andromeda no hace conexiones salientes.", "alternative": alt}
            for i, _p, lbl, alt in _NEEDS_NETWORK]


def report(pol=None) -> dict:
    """Informe único: estado, funciones no disponibles, lo que sigue funcionando e intentos rechazados (propósito/host, agrupados)."""
    if pol is None:
        from app.security.netpolicy import policy as pol
    bloqueados: dict[tuple[str, str], int] = {}
    for e in pol.log(500):
        if not e.get("allowed"):
            k = (str(e.get("purpose", "")), str(e.get("host", "")))
            bloqueados[k] = bloqueados.get(k, 0) + 1
    return {"offline": bool(pol.offline()), "unavailable": unavailable_offline(pol), "still_works": list(STILL_WORKS),
            "blocked_attempts": [{"purpose": p, "host": h, "count": n} for (p, h), n in sorted(bloqueados.items())]}
