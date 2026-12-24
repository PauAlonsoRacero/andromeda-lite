# Flujo 4: enrutado

```mermaid
flowchart TD
  S[Señales] --> RQ[Requisitos duros -> modelos elegibles]
  RQ --> DF[Dificultad calibrada]
  DF --> SW{¿El modelo cargado puede con la tarea?}
  SW -- sí y dificultad < margen --> KEEP[Mantener modelo cargado]
  SW -- no --> PICK[Elegir nivel óptimo]
  KEEP --> RUN[Ejecutar]
  PICK --> RUN
  RUN --> VR{¿Tarea verificable y falla?}
  VR -- sí --> UP[Subir 1 nivel como máximo]
  VR -- no --> DONE[Registrar señales para aprender]
  UP --> DONE
```

**Texto equivalente.** Requisitos duros → elegibles → dificultad → mantener el modelo cargado si puede → si una tarea verificable falla, subir como máximo un nivel. Pendiente de P23.
