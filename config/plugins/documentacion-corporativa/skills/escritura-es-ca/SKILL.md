---
name: escritura-es-ca
description: "Corrige y mejora textos corporativos en castellano y catalán: ortografía, puntuación, concordancias, claridad, tono profesional, calcos y terminología homogénea, sin cambiar el sentido ni el contenido técnico. Úsala cuando pidan corregir el texto, revisar la redacción o pasar a registro formal una carta, un informe o una comunicación de empresa en castellano o en catalán."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Corrección de textos corporativos (es/ca)"
  andromeda-triggers: "corrige el texto corregir el texto faltas de ortografía ortografía tildes revisa la redacción mejorar la redacción puntuación calcos tono profesional registro formal estilo rae iec termcat catalán castellano corregeix el text faltes d'ortografia revisa la redacció"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Revisión editorial que respeta el contenido: mejora la forma, no cambia hechos, cifras ni decisiones. El texto se corrige en local y no sale del equipo.

1. **Idioma y registro**: detecta si es castellano o catalán (o mixto) y el destinatario (cliente, dirección, equipo, administración); fija el tono profesional adecuado.
2. **Ortografía y gramática**: tildes, concordancias, preposiciones, puntuación, y normas de la RAE o del IEC según el idioma.
3. **Calcos y anglicismos**: sustituye los innecesarios («realizar un seguimiento» por «hacer el seguimiento»; en catalán, calcos del castellano) y mantén los términos técnicos aceptados.
4. **Claridad**: frases de menos de 25 palabras, voz activa, sin muletillas ni redundancias; un asunto por párrafo.
5. **Terminología**: unifica nombres de producto, siglas (desarrolladas la primera vez) y formatos de fechas, cifras y unidades.
6. **Cifras y nombres propios**: no se modifican; si algo parece erróneo, se señala, no se corrige a escondidas.
7. Entrega el texto corregido y la lista de cambios relevantes.

## Ejemplo
«Se procederá a realizar la implementación del sistema en fecha 12/03» queda «Implantaremos el sistema el 12 de marzo.» Cambio: voz activa, fórmula más directa, fecha escrita completa; el sentido no varía.

## Cuándo no usarla
Para redactar un documento desde cero, traducir contenido técnico o revisar código.

## Formato de salida
Texto corregido completo y una lista breve de cambios con motivo, y las dudas marcadas aparte.

## Verificación
El texto conserva cifras, nombres y decisiones, el registro es uniforme y cada cambio de fondo está explicado.
