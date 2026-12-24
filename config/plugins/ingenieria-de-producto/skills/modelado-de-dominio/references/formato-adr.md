# Formato de los ADR

Viven en docs/adr/ con numeración correlativa: 0001-titulo-corto.md, 0002-… Crea la carpeta solo cuando haga falta el primero. Para numerar, busca el número más alto y suma uno.

## Plantilla
```md
# Título corto de la decisión

1–3 frases: el contexto, qué se decidió y por qué.
```
Un ADR puede ser un solo párrafo. Su valor es dejar constancia de QUE se decidió y POR QUÉ.

## Secciones opcionales (solo si aportan)
- **Opciones consideradas**: cuando merece la pena recordar las descartadas.
- **Consecuencias**: cuando hay efectos no evidentes más adelante.

## Cuándo proponer un ADR (las tres a la vez)
1. **Difícil de revertir**: cambiar de idea después cuesta de verdad.
2. **Sorprendente sin contexto**: alguien que lea el código se preguntará «¿por qué así?».
3. **Fruto de una alternativa real**: había opciones de verdad y se eligió una por motivos concretos.
Si falta una, no hay ADR.

## Cuando la decisión cambia
El código dice QUÉ hace la aplicación y es la fuente de verdad; el ADR añade el PORQUÉ. Si el código se aleja de un ADR, escribe uno nuevo para la decisión nueva y menciona la anterior en «Opciones consideradas» («lo hicimos así y lo dejamos porque…»). En proyectos sin control de versiones, marca el antiguo como «sustituido por 00NN» en lugar de borrarlo.

## Ejemplos que SÍ
- «Guardamos los importes en céntimos enteros, no en decimales» (difícil de revertir, sorprende, había alternativa).
- «Un solo modelo cargado a la vez en memoria» (restricción de hardware que condiciona el diseño).

## Ejemplos que NO
- «Usamos la librería de fechas X» si cambiarla es trivial.
- «Las funciones se nombran en español» (convención, va en las instrucciones del proyecto).
