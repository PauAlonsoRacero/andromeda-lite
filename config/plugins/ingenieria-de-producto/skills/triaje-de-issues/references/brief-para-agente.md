# Brief para agente

El brief es el contrato del que trabajará quien implemente (otro agente o una persona), quizá semanas después. El issue original es contexto; el brief manda.

## Principios
- **Duradero antes que preciso**: el código cambiará. Describe interfaces, tipos y contratos de comportamiento; nombra tipos, firmas o formas de configuración que deba buscar. No cites rutas de archivo ni números de línea.
- **Comportamiento, no procedimiento**: qué debe hacer el sistema, no cómo programarlo. Bien: «La configuración de una skill acepta un campo opcional de programación con una expresión cron». Mal: «Abre tal archivo y añade un campo en la línea 42».
- **Criterios completos**: cada uno comprobable por separado. Bien: «Con el ejemplo adjunto, el PDF contiene 2 imágenes». Mal: «La exportación funciona».
- **Alcance explícito**: lo que queda fuera, para que no se añadan extras.

## Plantilla
```md
## Brief

**Categoría:** fallo / mejora
**Resumen:** una línea con lo que debe pasar

**Comportamiento actual:**
Qué pasa ahora (en un fallo, lo roto; en una mejora, el punto de partida).

**Comportamiento deseado:**
Qué debe pasar después, incluidos casos límite y errores.

**Interfaces y contratos:**
- Tipos, funciones o configuraciones implicadas y cómo deben comportarse.

**Criterios de aceptación:**
- [ ] Criterio 1
- [ ] Criterio 2

**Fuera de alcance:**
- Lo que no se debe tocar.

**Verificación hecha en el triaje:** pasos de reproducción y resultado.
```

## Listo para persona
Misma estructura, más una línea: por qué no se delega (decisión de criterio, acceso externo, diseño pendiente, prueba manual).
