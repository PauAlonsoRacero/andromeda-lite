# Formato del glosario

```md
# Nombre del contexto

Una o dos frases: qué es este contexto y por qué existe.

## Lenguaje

**Pedido**:
Solicitud de compra de un **Cliente** con una o más líneas.
_Evitar_: compra, transacción

**Factura**:
Petición de pago de un **Pedido**, enviada a su **Cliente** tras la entrega.
_Evitar_: recibo, cobro
```

## Reglas
- **Toma partido**: si hay varias palabras para un concepto, elige una y lista las demás en _Evitar_.
- **Definiciones cortas**: una o dos frases; qué ES, no qué hace.
- **Negrita para otros términos** del glosario dentro de una definición, y que la frase diga cómo se relacionan.
- **Solo términos del dominio**: conceptos generales de programación (tiempo de espera, tipos de error, utilidades) no entran aunque se usen mucho. Pregunta: ¿es propio de este negocio o es programación general?
- **Agrupa** bajo subtítulos cuando aparezcan grupos naturales; si todo es un área, lista plana.
- **Sin implementación**: ni tablas, ni clases, ni rutas. Eso va en el código o en los ADR.

## Uno o varios contextos
- Un contexto (lo habitual): un GLOSSARY.md en la raíz.
- Varios: GLOSSARY-MAP.md en la raíz con cada contexto, dónde vive y cómo se relaciona con los demás; un GLOSSARY.md en cada carpeta de contexto.

## Idioma
Escribe el glosario en el idioma en que habla el negocio. Si el código usa otro idioma, añade el nombre en código entre paréntesis solo cuando ayude a encontrarlo.
