# Rendimiento

## Un modelo a la vez
La versión Lite mantiene un solo modelo cargado en Ollama para no agotar la memoria.

## Caché de prefijo
Ollama reutiliza el cálculo del prompt cuando el principio del prompt no cambia; por eso lo estable va primero.

## Contexto
El tamaño de contexto (num_ctx) se calcula según la memoria disponible y el modelo, nunca con un valor fijo.
