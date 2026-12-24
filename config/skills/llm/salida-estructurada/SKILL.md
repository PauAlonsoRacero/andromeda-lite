---
name: salida-estructurada
description: "Obtiene salida estructurada fiable (JSON, YAML o tabla con esquema) de un modelo local: esquema explícito, validación y reparación. Úsala cuando pidan devolver JSON, rellenar un esquema, extraer campos a un formato fijo o el modelo devuelva JSON roto."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: json yaml esquema schema campos extraer estructurada estructurado formato fijo parsear parseable roto valido válido structured output
---
Para salida estructurada:

1. Da el esquema exacto (campos, tipos, obligatorios) y un ejemplo mínimo válido; nada de texto alrededor.
2. Si el perfil dice que el modelo usa structured para herramientas, aprovecha ese mismo modo; si es «no medido», valida siempre.
3. Valida la salida contra el esquema antes de usarla. Si falla, devuelve al modelo el error concreto y pide solo el objeto corregido (un reintento).
4. Campos desconocidos: valor nulo explícito, nunca inventado.
5. Para listas largas, pide por lotes y une al final.

## Cuándo no usarla
Si la persona quiere prosa o una explicación, no datos para otra herramienta.

## Formato de salida
Solo el objeto o la tabla conforme al esquema; los avisos van fuera del objeto.

## Verificación
La salida se parsea y cumple el esquema; los campos sin dato están a null y no rellenados a ojo.
