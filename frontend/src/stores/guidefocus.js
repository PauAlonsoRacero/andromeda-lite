/** guidefocus.js — Qué tarea de la guía hay que enseñar al abrirla desde un punto de entrada («?» de Artefactos, Proyectos…). */
import { createSignal } from 'solid-js'
export const [guideFocus, setGuideFocus] = createSignal('')
export function abrirGuia(taskId) {
  setGuideFocus(String(taskId || ''))
  window.dispatchEvent(new CustomEvent('andromeda:open-settings', { detail: 'guide' }))
}
