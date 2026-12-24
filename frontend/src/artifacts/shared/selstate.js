/**
 * selstate.js — ART2-009: selección activa del entorno abierto. Cada entorno (Docs, Slides, Hoja) la publica como referencia
 * ESTRUCTURADA ({ref, snippet}); la columna de chat la manda como contexto y los comentarios la usan de ancla.
 */
import { createSignal } from 'solid-js'
export const [activeSelection, setActiveSelection] = createSignal(null)
/** Diapositiva que se está viendo (base 0): «borra el título» se refiere a ella aunque no haya nada marcado. */
export const [viewing, setViewing] = createSignal(null)
