# Flujo 1: de la petición a la respuesta

```mermaid
flowchart TD
  A[Mensaje del usuario] --> B[Señales en paralelo: complejidad, modalidad, intención explícita, riesgo/PII, estado del sistema]
  B --> C{Requisitos duros}
  C -- imagen --> C1[Solo modelos con visión verificada]
  C -- herramientas --> C2[Solo modelos con tools verificadas]
  C -- ctx insuficiente --> C3[Compactar/RAG o modelo con más contexto]
  C --> D[Receta -> nivel/modelo + penalización por swap]
  D --> E[Presupuesto de tokens por bloque]
  E --> F[Prompt: prefijo estable + variable al final + spotlighting]
  F --> G[AgentLoop: inferencia]
  G --> H{¿Llamadas a herramientas?}
  H -- no --> Z[Respuesta + trazas + feedback]
  H -- sí --> I[Pipeline de permisos]
  I --> J[Ejecutar / sandbox / gateway MCP]
  J --> K[Sonda de inyección + tope de tokens + marcador]
  K --> L{¿Supera umbral de contexto?}
  L -- sí --> M[ContextEditor: borrar resultados -> resumir]
  L -- no --> G
  M --> G
```

**Texto equivalente.** Señales → requisitos duros (visión, herramientas, contexto) → receta y penalización por cambio de modelo → presupuesto de tokens → prompt con prefijo estable → bucle (P4): si hay llamadas, pipeline de permisos (Flujo 2), ejecución, sonda de inyección (P50) y tope; si el contexto supera el umbral, ContextEditor (Flujo 3).
