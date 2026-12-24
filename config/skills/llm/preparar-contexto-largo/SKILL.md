---
name: preparar-contexto-largo
description: "Prepara documentos o conversaciones largas para que quepan en el contexto efectivo del modelo: trocea, prioriza y cita. Úsala cuando el material sea muy extenso, no quepa en la ventana o haya que meter muchos archivos en una sola consulta."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: contexto largo ventana extenso larguisimo larguísimo cabe caben tokens trocear fragmentar chunks muchos archivos context window long context
---
Para preparar contexto largo:

1. Mira en el perfil del modelo activo el **contexto efectivo medido**. Si es «no medido», trabaja con un presupuesto prudente (la mitad de la ventana configurada) y dilo: el nominal no es una capacidad medida.
2. Reserva sitio para la respuesta y las instrucciones antes de llenar con material.
3. Pon primero lo que responde a la pregunta (búsqueda en el índice o read_doc_chunk), después el contexto de apoyo; descarta duplicados.
4. Trocea por secciones naturales (títulos, funciones), nunca a mitad de frase, y etiqueta cada trozo con su origen.
5. Si no cabe, resuelve por partes y combina, indicando qué partes no se vieron.

## Cuándo no usarla
Si el material cabe holgadamente o la pregunta no depende del texto completo.

## Formato de salida
Plan de trozos (orden, origen, tamaño estimado) y la respuesta con referencias a cada trozo.

## Verificación
La suma estimada de tokens queda por debajo del presupuesto; cada afirmación remite a un trozo leído.
