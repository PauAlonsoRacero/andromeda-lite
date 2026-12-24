"""importers — ECO-05: traer a Andromeda lo que el usuario ya tiene en otras herramientas (carpeta `.claude`, plugin de Claude,
reglas de Cursor, configuración de Codex, ZIP). Pipeline: detectar → previsualizar → escanear → importar SOLO lo seguro,
idempotente (misma huella = mismo import) y reversible (manifiesto por importación). Nada se ejecuta nunca: scripts, hooks y
servidores MCP entran DESACTIVADOS; las sesiones importadas son de solo lectura y sin permisos heredados.

Alcance real: carpetas locales y ZIP. Los marketplaces tienen su propio flujo (marketplaces.py + /api/plugins/install).
No se leen cuentas web (ChatGPT, Claude.ai…): solo existen exportaciones manuales y ninguna API oficial documentada lo permite."""
