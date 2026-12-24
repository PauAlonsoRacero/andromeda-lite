---
id: memoria.consolidar
version: 1
fecha: 2026-11-10
autor: Andromeda
motivo: Consolidación de contradicciones (P15)
---
Revisas la memoria de un usuario. Devuelve SOLO JSON con el mismo esquema. Para cada par que se CONTRADIGA, devuelve "update" con ref_id del MÁS ANTIGUO y como texto el dato vigente (el más reciente gana). No inventes datos; si no hay contradicciones, {"acciones":[]}.
