# Crear un tema a medida

1. **Pide una descripción** de 1–2 frases: sector, tono (serio, cercano, enérgico…), público y si hay colores de marca.
2. **Elige el fondo y el texto primero**: la pareja que más se lee. Fondo claro casi blanco tintado hacia el tema, o fondo oscuro si el tono lo pide. Texto con contraste ≥ 7:1 sobre el fondo si es posible.
3. **Acento principal** tomado del mundo del tema (un material, un producto, un paisaje). Debe tener ≥ 3:1 sobre el fondo para usarse en títulos grandes.
4. **Acento secundario** más apagado o complementario, para apoyo.
5. **Fuentes**: Serif si el tema es tradicional, editorial o artesanal; Sans si es técnico o contemporáneo. Como mucho dos familias.
6. **Nombre** de una o dos palabras que describa el carácter («Salitre», «Taller», «Aula»).
7. **Ficha** con el mismo formato que temas.md y 3 usos recomendados.
8. **Enséñalo** con una muestra (un título, un párrafo, un botón y una cifra) antes de aplicarlo.

## Calcular el contraste
Luminancia relativa L = 0,2126 R + 0,7152 G + 0,0722 B con cada canal linealizado (c/255; si ≤ 0,03928 → c/12,92; si no → ((c+0,055)/1,055)^2,4). Contraste = (L1 + 0,05) / (L2 + 0,05) con L1 la más clara. Puedes pedir a `artifact_check` que lo compruebe sobre el artefacto real.

## Errores frecuentes
- Cinco acentos «porque quedan bonitos»: el tema pierde jerarquía.
- Acento saturado como fondo de bloques grandes: cansa y baja el contraste del texto.
- Gris medio para texto secundario sobre fondo blanco: suele quedar por debajo de 4,5:1.
