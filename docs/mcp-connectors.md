# Conectores MCP — versiones fijadas (F48)

Cada conector se lanza con una **versión exacta** (`config/mcp_servers.yaml`).
`tests/test_mcp_pinned_versions_f48.py` falla si aparece `@latest` o falta la versión.

**Cómo subir una versión:** edita `command` e `install` del conector, ejecuta la
suite, **prueba el conector real** (activarlo, listar sus herramientas, una
llamada de prueba) y anota aquí la fecha de la revisión.

| Conector | Paquete (versión fijada) | Origen declarado en el catálogo |
|---|---|---|
| git | `mcp-server-git==2026.10.19` (PyPI) | github.com/modelcontextprotocol/servers |
| playwright | `@playwright/mcp@0.0.83` (npm) | github.com/microsoft/playwright-mcp |
| pandoc | `mcp-pandoc==0.11.1` (PyPI) | github.com/vivekVells/mcp-pandoc |
| notion | `@notionhq/notion-mcp-server@2.5.2` (npm) | github.com/makenotion/notion-mcp-server |
| linear | `mcp-remote@0.15.1` (npm) → mcp.linear.app | linear.app/docs/mcp |
| figma | `figma-developer-mcp@0.13.2` (npm) | github.com/GLips/Figma-Context-MCP |
| obsidian | `mcp-obsidian==0.2.3` (PyPI) | github.com/MarkusPfundstein/mcp-obsidian |
| aws | `awslabs.aws-documentation-mcp-server==1.2.3` (PyPI) | github.com/awslabs/mcp |
| gmail | `@artymclabin/gmail-mcp@1.2.3` (npm) | github.com/ArtyMcLabin/Gmail-MCP-Server |
| google-calendar | `@cocal/google-calendar-mcp@2.7.0` (npm) | github.com/nspady/google-calendar-mcp |

Versiones tomadas de los registros (PyPI y npm) el 19-oct-2026. **No se ha
ejecutado cada conector con esa versión**: está pendiente la revisión manual de
la primera subida (arrancar, `tools/list` y una llamada de prueba por conector).
El "mantenedor" es el propietario del repositorio indicado; no se ha auditado el
código de ninguno.
