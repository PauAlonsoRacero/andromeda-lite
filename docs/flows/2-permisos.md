# Flujo 2: pipeline de permisos (inspirado en el modo automático de Claude Code)

```mermaid
flowchart TD
  T[Llamada a herramienta] --> N0{Nivel 0: reglas deny/ask del usuario}
  N0 -- deny --> X[Denegar y devolver al modelo]
  N0 -- ask --> H[Preguntar al humano con acción literal + hash]
  N0 -- sin regla --> N1{Nivel 1: solo lectura de confianza o lectura en workspace}
  N1 -- sí --> OK[Permitir]
  N1 -- no --> N2{Nivel 2: escritura en workspace, sesión NO contaminada y hay versionado}
  N2 -- sí --> OK
  N2 -- no --> N3[Nivel 3: Guard reglas + etapa B opcional]
  N3 -- allow --> OK
  N3 -- deny --> X
  N3 -- duda --> H
  X --> C{¿3 seguidas o 20 totales?}
  C -- sí --> P[Parar el bucle y preguntar]
  C -- no --> R[El modelo busca otra vía]
  OK --> S[Ejecutar dentro del sandbox si procede]
  S --> W[Sonda de inyección sobre la salida]
```

**Texto equivalente.** Implementado en `core/permissions.py` (`PIPELINE`): nivel 0 reglas del usuario (deny gana) → nivel 1 lecturas → nivel 2 escritura en workspace sin contaminación → nivel 3 guard (P49). Las denegaciones las cuenta `core/agent_loop.DenialCounter` (3 seguidas / 20 en total).

## Después del permiso: el diario de acciones

Lo que escribe se apunta antes de ejecutarse (`agent/effect_journal.py`) y se cierra con su resultado. Antes de pedir permiso, el bucle mira si la
misma acción consta de antes de un corte:

| Lo que consta | Cómo se comprueba | Qué hace |
|---|---|---|
| Hecha, pero el modelo no recibió el resultado | Diario | No la repite la primera vez que la pide |
| Cambio de archivo sin resultado | Disco: igual que lo previsto, igual que antes o ninguna de las dos (`data/file_evidence.py`) | No la repite, la hace o pregunta |
| Orden, conector o servicio sin resultado | No se puede comprobar | Pregunta siempre, aunque el modo de permisos la permitiera |

Si no se puede apuntar la intención, la acción no empieza. Límites: la salida parcial de una orden cortada no se conserva, y las acciones cuyo
fallo devuelve el propio servicio cuentan como fallidas.
