/**
 * viz.js — estado compartido por los gráficos y animaciones del chat (1.2).
 *  · Grupo: los gráficos de un mismo mensaje comparten selección (elegir «Norte» en uno se ve en los demás).
 *  · Activo: qué gráfico recibe las órdenes cortas por voz (el último que la persona ha tocado y sigue en pantalla).
 */
import { createSignal } from 'solid-js'

const grupos = new WeakMap()
/** Grupo del mensaje que contiene `el`. { charts: [{ id, spec() }], brush(), setBrush(), cube(), setCube() } */
export function vizGroup(el) {
  const host = el.closest('.msg') || el
  if (!grupos.has(host)) {
    const [brush, setBrush] = createSignal(null), [cube, setCube] = createSignal(null), [charts, setCharts] = createSignal([])
    grupos.set(host, { brush, setBrush, cube, setCube, charts, setCharts })
  }
  return grupos.get(host)
}

let activo = null
/** Marca este gráfico como activo. `ctl`: { labels(), run(orden) → boolean }. */
export const activateViz = (ctl) => { activo = ctl }
export const releaseViz = (ctl) => { if (activo === ctl) activo = null }
export const activeViz = () => activo
