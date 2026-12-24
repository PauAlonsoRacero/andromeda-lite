---
name: propuesta-comercial
description: "Redacta una propuesta comercial o de servicios para un cliente: resumen ejecutivo, comprensión de la necesidad, solución y alcance, entregables, calendario, equipo, inversión y condiciones, supuestos, y siguientes pasos, sin prometer más de lo entregable. Úsala cuando pidan una propuesta comercial, una oferta de servicios, una propuesta técnico-económica o una oferta para un cliente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Propuesta comercial y oferta de servicios"
  andromeda-triggers: "propuesta comercial oferta de servicios propuesta técnico-económica oferta económica oferta para cliente alcance y entregables condiciones comerciales inversión propuesta de valor business proposal sales proposal service proposal proposta comercial"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "business-growth/skills/contract-and-proposal-writer"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Propuesta que gana por claridad y se puede cumplir. Los datos del cliente y los precios se manejan en local; la oferta la aprueba quien tiene la firma comercial antes de enviarse.

1. **Resumen ejecutivo**: el problema del cliente, la solución y el beneficio principal en un párrafo.
2. **Comprensión de la necesidad**: con las palabras y datos del cliente; marca lo que se supone.
3. **Solución y alcance**: qué se hace, cómo y qué queda fuera.
4. **Entregables y criterios de aceptación** medibles.
5. **Calendario y equipo**: fases, hitos, roles y dedicación.
6. **Inversión**: desglose por fase o concepto, impuestos aparte, validez de la oferta y forma de pago.
7. **Condiciones**: dependencias del cliente, cambios de alcance, garantía, confidencialidad y protección de datos.
8. **Riesgos y supuestos** principales y cómo se gestionan.
9. **Siguientes pasos**: decisión, fecha y contacto.
10. Revisa que la propuesta no prometa nada que la dirección técnica no haya validado.

## Ejemplo
«Migración del correo de 250 buzones a la nube en 8 semanas por 24.500 euros más IVA. Incluye formación; no incluye archivado histórico. Supuesto: el cliente facilita accesos de administrador en la semana 1. Oferta válida 30 días.»

## Cuándo no usarla
Para responder a un pliego de licitación pública, redactar un contrato o contestar un ticket de soporte.

## Formato de salida
Documento de cinco a diez páginas con las secciones numeradas, tabla de inversión y calendario.

## Verificación
El alcance y las exclusiones son explícitos, el precio cuadra con el desglose y los supuestos y la validez figuran por escrito.
