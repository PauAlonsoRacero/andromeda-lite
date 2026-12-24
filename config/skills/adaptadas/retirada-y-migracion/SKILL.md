---
name: retirada-y-migracion
description: "Planifica y ejecuta la retirada de un sistema, una API o una función y la migración de quien lo usa: decidir si retirarlo, construir el sustituto, avisar con guía de migración, migrar por partes con estrangulador, adaptador o interruptor, cambios en tablas sin parada (expandir y contraer) y borrar lo viejo con pruebas. Úsala cuando pidan retirar o sustituir algo antiguo o migrar a otra implementación."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "search_files find_symbol read_file edit_file write_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Retirada y migración"
  andromeda-triggers: "retirar sistema deprecar deprecación obsoleto sustituir la API antigua migrar a la nueva versión renombrar columna sin parada expandir y contraer strangler código zombi deprecation migration sunset legacy retirada migració"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/deprecation-and-migration"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
El código es un coste: lo que nadie usa se retira, pero cada comportamiento observable tiene a alguien que depende de él.

1. **¿Retirar?** Quién lo usa (`search_files`, `find_symbol` y los registros de uso), cuánto cuesta mantenerlo y qué lo sustituye. Si no hay sustituto, no se retira.
2. **Tipo**: aconsejada (se avisa y se deja) u obligatoria (fecha límite y apoyo para migrar). La obligatoria exige que el sustituto ya funcione.
3. **Construye el sustituto** y comprueba que cubre los casos reales, no solo los documentados.
4. **Avisa**: qué se retira, por qué, desde cuándo, qué usar en su lugar y una guía de migración con un ejemplo antes y después.
5. **Migra por partes**, con uno de estos patrones:
   - **Estrangulador**: lo nuevo al lado, se van moviendo llamadas hasta que lo viejo queda sin uso.
   - **Adaptador**: la interfaz vieja llama por dentro a lo nuevo.
   - **Interruptor**: se activa lo nuevo para un porcentaje y se puede volver atrás.
   - **Tablas sin parada**: expandir (añadir lo nuevo), copiar datos, mover lectores y escritores, contraer (quitar lo viejo).
6. **Borra lo viejo** solo con uso cero medido y tests en verde (`run_command`, con permiso). Pide confirmación antes de borrar.

## Ejemplo
Renombrar la columna «telefono» a «movil»: añadir «movil», escribir en las dos, copiar históricos, cambiar lecturas a «movil», dejar de escribir «telefono», una versión después borrar «telefono».

## Versión compacta
Comprueba quién lo usa y que el sustituto funciona. Avisa con guía de migración y fecha. Migra por partes (lo nuevo al lado, mover llamadas, poder volver atrás). Borra lo viejo solo con uso cero y tests en verde, con confirmación.

## Ampliación
- Código zombi: sin dueño ni uso medido; asígnale dueño o retíralo, no lo dejes a medias.
- Mide el uso real antes de la fecha límite y avisa otra vez a quien siga usándolo.
- Mantén las dos rutas probadas mientras convivan.

## Cuándo no usarla
Para diseñar un esquema nuevo (diseno-esquema-bd) o un refactor interno sin usuarios afectados (refactoring).

## Formato de salida
Decisión razonada, plan por fases con patrón elegido, aviso con guía de migración y criterio para borrar.

## Verificación
Hay sustituto probado antes de retirar, cada fase permite volver atrás y el borrado espera a uso cero medido.
