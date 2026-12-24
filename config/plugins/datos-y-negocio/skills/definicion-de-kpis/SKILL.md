---
name: definicion-de-kpis
description: "Define un cuadro de indicadores (KPI) alineado con los objetivos: árbol de métricas, ficha de cada indicador con fórmula, fuente, frecuencia, propietario, meta y umbrales, diferencia entre indicadores de resultado y de proceso, y calidad del dato. Úsala cuando pidan definir KPI, un cuadro de mando, OKR o indicadores para medir un área, un servicio o un proyecto."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Definición de KPI y cuadro de mando"
  andromeda-triggers: "kpi kpis indicadores clave cuadro de mando okr objetivos y resultados clave definición de indicadores fórmula del indicador meta umbral semáforo indicadores de resultado indicadores de proceso indicadores de gestión key performance indicators indicadors clau quadre de comandament"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Pocos indicadores, bien definidos y con dueño; lo que no se puede medir de forma fiable se marca como hueco, no se inventa. Los datos de negocio se analizan en local.

1. **Objetivo**: qué decisión debe apoyar el cuadro y quién lo usa.
2. **Árbol de métricas**: objetivo, indicadores de resultado (lo que se consigue) e indicadores de proceso (lo que lo impulsa); máximo 5 a 7 por área.
3. **Ficha de cada KPI**: nombre, definición, fórmula exacta, unidad, fuente de datos, frecuencia, propietario, meta y umbrales (verde, ámbar y rojo).
4. **Calidad del dato**: quién lo mantiene, cómo se valida y qué hacer si falta.
5. **Interpretación**: qué acción dispara cada umbral y cómo se evitan efectos perversos (un KPI aislado se manipula).
6. **Presentación**: periodo, comparativa con el periodo anterior y objetivo, y tendencia.
7. **Revisión**: cadencia y criterio para retirar o cambiar indicadores.

## Ejemplo
Servicio de soporte: KPI «Resolución en plazo» = tickets resueltos dentro del SLA entre tickets resueltos del mes; fuente: herramienta de tickets; mensual; propietario: jefe de soporte; meta 95 %; verde igual o superior al 95, ámbar 90 a 95, rojo inferior a 90; pareja con satisfacción para evitar cerrar rápido y mal.

## Cuándo no usarla
Para un informe mensual ya con datos, un análisis estadístico o un gráfico concreto.

## Formato de salida
Fichas en tabla (KPI | fórmula | fuente | frecuencia | propietario | meta | umbrales) y el árbol de indicadores.

## Verificación
Cada fórmula se puede recalcular, cada indicador tiene propietario y fuente y los huecos de datos figuran como tales.
