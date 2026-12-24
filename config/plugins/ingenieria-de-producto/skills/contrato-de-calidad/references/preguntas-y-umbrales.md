# Cuatro preguntas y valores por defecto

Una pregunta cada vez. Cada una con tu suposición y el valor por defecto.

**P1. Además del suelo, ¿qué quieres exigir?** (a) cobertura del código nuevo (b) análisis de seguridad (c) presupuestos de rendimiento (d) accesibilidad (e) fronteras de arquitectura.
Por defecto: (a) y (b). Di lo que cuesta cada una: (c) y (d) necesitan una URL en marcha; (e) necesita escribir reglas.

**P2. Si una comprobación falla a mitad de tarea, ¿bloquea o avisa?**
Por defecto: bloquear el suelo y avisar el resto las dos primeras semanas.

**P3. ¿Tienes números o mido dónde estás y lo mantengo?**
Por defecto: medir y mantener (trinquete). Un número inventado se acaba ignorando.

**P4. ¿Cuánto puede tardar la comprobación antes de devolverte el trabajo?**
Por defecto: unos 90 s al final de la tarea; sin límite en integración continua.

## Valores por defecto razonables
| Dimensión | Regla por defecto |
|---|---|
| Tipos y lint | cero errores con la configuración del proyecto |
| Cobertura | líneas cambiadas ≥ 80 %, o trinquete sobre la cifra actual |
| Seguridad del código | nada de severidad alta o superior |
| Dependencias | sin vulnerabilidades altas conocidas |
| Accesibilidad | cero problemas críticos o graves |
| Rendimiento web | LCP ≤ 2,5 s y CLS ≤ 0,1 |
| Tolerancia del trinquete | 0,5 % |

## Plantilla del archivo
```md
# Calidad

Revisado: fecha · por quién

## Suelo (siempre)
- Sin supresiones nuevas (noqa, type: ignore, eslint-disable, ts-ignore)
- Sin funciones sin implementar ni excepciones tragadas
- Sin tests saltados o borrados sin motivo en el mensaje del cambio
- Sin secretos en el código
- Este archivo no se rebaja para que un cambio pase

## Exigido con números
| Dimensión | Regla | Comprobado con | Cuándo |
|---|---|---|---|

## Medido, aún no exigido
| Dimensión | Hoy | Objetivo | Fecha |
```
