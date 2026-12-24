---
name: crear-servidor-mcp
description: "Diseñar e implementar un servidor MCP (Python o TypeScript) para conectar Andromeda con una API o servicio. Úsala cuando pidan crear un servidor o conector MCP para una API."
license: MIT
metadata:
  andromeda-triggers: mcp servidor mcp conector integración api crear conector model context protocol
  andromeda-display-name: Crear un servidor MCP
  andromeda-modes: chat, code
  andromeda-plugin: creador
---
1. Entiende la API: autenticación, recursos y límites de uso. Lista 5–10 herramientas útiles con nombre en snake_case y descripción orientada a la tarea («buscar_facturas_por_cliente», no «get_invoices»).
2. Esquemas de entrada estrictos (tipos, enumeraciones, máximos) y salidas cortas y estructuradas; errores con mensaje accionable.
3. Herramientas de solo lectura primero; las que escriben, aparte y claramente marcadas.
4. Implementa con el SDK oficial (Python `mcp` o TypeScript `@modelcontextprotocol/sdk`), transporte stdio.
5. Prueba cada herramienta con 2–3 casos y documenta cómo añadirlo a Andromeda: entrada en Conectores con comando, clave necesaria y variables.

## Cuándo no usarla
Si solo hay que usar un servidor MCP que ya existe, o el servicio ya tiene un conector oficial.

## Formato de salida
Estructura del servidor, herramientas con su esquema, instrucciones de ejecución local y un ejemplo de llamada.

## Verificación
Comprueba que cada herramienta valida sus argumentos, no expone secretos y se puede probar sin red.
