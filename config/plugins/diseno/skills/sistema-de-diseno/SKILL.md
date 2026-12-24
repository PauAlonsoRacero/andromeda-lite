---
name: sistema-de-diseno
description: "Definir o documentar tokens (color, tipo, espacio), componentes y reglas de uso coherentes. Úsala cuando pidan tokens, una guía de estilo o un design system."
license: MIT
metadata:
  andromeda-triggers: sistema de diseño design system tokens paleta tipografía componentes guía de estilo
  andromeda-display-name: Sistema de diseño
  andromeda-modes: chat, code
  andromeda-plugin: diseno
---
Entrega tokens como variables CSS: colores (primario, superficies, texto con contraste comprobado en claro y oscuro), escala tipográfica (4–6 tamaños), espaciado (múltiplos de 4), radios y sombras. Para cada componente básico (botón, campo, tarjeta): variantes, estados y cuándo usarlo. Señala incoherencias del diseño actual.

## Cuándo no usarla
Si es un cambio puntual de estilo sin necesidad de tokens ni componentes compartidos.

## Formato de salida
Tokens (color, tipografía, espaciado), componentes y reglas de uso, en tablas.

## Verificación
Comprueba que cada token se usa al menos una vez y que no hay valores duplicados con otro nombre.
