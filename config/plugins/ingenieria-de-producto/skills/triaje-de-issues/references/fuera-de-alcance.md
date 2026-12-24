# Carpeta de rechazados (fuera de alcance)

Una carpeta en el repositorio (por ejemplo .out-of-scope/ o docs/fuera-de-alcance/) guarda las peticiones de mejora rechazadas.

## Para qué sirve
1. **Memoria**: por qué se rechazó algo, aunque el issue se cierre.
2. **Duplicados**: si llega otra vez lo mismo, se enseña la decisión anterior en lugar de volver a discutirla.

## Estructura
Un archivo por CONCEPTO, no por issue: modo-oscuro.md, sistema-de-plugins.md. Varios issues que piden lo mismo se agrupan en el mismo archivo.

## Formato
Estilo de documento breve de diseño, no de ficha:
```md
# Modo oscuro

Este proyecto no ofrece modo oscuro ni temas de interfaz.

## Por qué queda fuera
Explicación con el motivo técnico o de producto, con ejemplos.

## Qué haría falta para reconsiderarlo
Condiciones concretas (por ejemplo, que el motor de estilos admita variables).

## Peticiones relacionadas
- #45 (2026-03), #112 (2026-09)
```

## Reglas
- Solo para mejoras RECHAZADAS. Lo que ya existe se cierra señalando dónde está; no se escribe aquí.
- Un fallo rechazado se cierra con una explicación educada, sin archivo.
- Antes de rechazar, busca si ya hay un archivo del mismo concepto y amplíalo.
- Tono respetuoso: quien pidió la mejora tenía un motivo.
