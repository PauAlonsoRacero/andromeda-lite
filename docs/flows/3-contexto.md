# Flujo 3: contexto

```mermaid
flowchart LR
  U[Uso de contexto] --> V{> 70% de num_ctx?}
  V -- no --> Q[Seguir]
  V -- sí --> W{¿Resultados antiguos borrables que ahorren >= clear_at_least?}
  W -- sí --> X1[Aviso de volcado a memoria -> borrar con marcador]
  W -- no --> Y[Resumir en 5 secciones con num_ctx explícito]
  X1 --> Z1{¿Sigue > 90%?}
  Z1 -- sí --> Y
  Y --> Z2[Resumen incremental guardado aparte]
```

**Texto equivalente.** Por encima del 70 % de `num_ctx`: primero borrar resultados antiguos con marcador; si no basta o sigue por encima del 90 %, resumen incremental (P45). Pendiente de P45.
