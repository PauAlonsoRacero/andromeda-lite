# DESIGN.md: reglas de diseño de los entornos

Lo leen el modelo (al planificar y al revisar) y las personas. Las cifras se comprueban en código (`environments/blueprint.py` y
`vision/design_guard.py`); si cambias una aquí, cámbiala allí.

## Jerarquía

- Una idea por sección. El título la afirma («Las renovaciones suben un 12 %»), no la anuncia («Resultados»).
- Tres niveles de texto como máximo en una misma vista: título, cuerpo y nota.
- El tamaño, el peso y el espacio marcan la importancia. El color confirma, nunca es la única señal.
- Un solo elemento dominante por vista: el titular, la cifra o el gráfico.

## Espacio

- Al menos un 35 % de la superficie queda en blanco.
- Todo se apoya en la retícula de 12 columnas y en la escala de espacios del tema (4, 8, 16, 24, 40, 64).
- Los elementos relacionados van juntos; entre grupos hay el doble de espacio que dentro de ellos.

## Texto

- Entre 40 y 60 palabras por diapositiva como máximo. Lo demás va a las notas del ponente.
- Líneas de 45 a 80 caracteres en documentos.
- Contraste mínimo 4,5:1 en texto normal y 3:1 en texto grande (24 px, o 18,7 px en negrita).

## Datos

- Cada cifra lleva su fuente. Sin fuente no se publica.
- El título del gráfico dice la conclusión; los ejes empiezan en cero en las barras.
- Seis series como máximo, distinguibles también en escala de grises.

## Prohibido

- `bg-indigo-500` y los degradados morado-azul genéricos: el color sale de los tokens del tema o de la marca.
- Muros de texto: párrafos de más de 60 palabras en una diapositiva o listas de más de 6 puntos.
- Tres tarjetas iguales con un icono cada una cuando el contenido no son tres cosas comparables.
- Emojis como iconos o viñetas.
- Sombras, brillos y bordes redondeados puestos por decoración.
- Texto centrado de más de dos líneas.
- Texto de relleno, cifras inventadas o logotipos que nadie ha aportado.
