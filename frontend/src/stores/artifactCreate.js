/**
 * artifactCreate.js — «Crear» desde cualquier sitio (Artefactos, el «+» del chat): pide al estudio que cree un artefacto de un
 * tipo con su plantilla y lo abra en su entorno. Es una petición pendiente que el estudio consume una sola vez.
 */
import { createSignal } from 'solid-js'

const [pending, setPending] = createSignal(null)

/** Tipos que se pueden crear desde la entrada «Crear» (en este orden) vacíos: el entorno ofrece sus muestras (EmptyStart.jsx). */
export const CREATE_ENTRIES = [
  { type: 'docs', template: 'blank', icon: 'file', key: 'create.doc' },
  { type: 'slides', template: 'empty', icon: 'slides', key: 'create.slides' },
  { type: 'sheet', template: 'vacia', icon: 'grid', key: 'create.sheet' },
  { type: 'design', template: 'empty', icon: 'palette', key: 'create.design' },
  { type: 'whiteboard', template: 'vacia', icon: 'board', key: 'create.board' },
  { type: 'data', template: 'empty', icon: 'chart', key: 'create.data' },
  { type: 'page', template: 'empty', icon: 'globe', key: 'studio.type_page' },
]

/** Pide crear un artefacto; `go` lleva a Artefactos (por defecto sí). */
export function requestCreate(type, template, go = true) {
  const e = CREATE_ENTRIES.find((x) => x.type === type)
  if (!e) return false
  setPending({ type, template: template || e.template, at: Date.now() })
  if (go && typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: 'artifacts' }))
  return true
}

/** El estudio toma la petición (y la borra) para no crear dos veces. */
export function takePendingCreate() {
  const p = pending()
  if (p) setPending(null)
  return p
}

export { pending as pendingCreate }

/** Abrir un artefacto ya creado (tarjeta del chat o del hilo): Artefactos lo recoge y lo abre en su entorno. */
const [artifactToOpen, setArtifactToOpen] = createSignal(null)
export { artifactToOpen, setArtifactToOpen }
export function openArtifact(id) {
  setArtifactToOpen(id)
  window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: 'artifacts' }))
}

/** Lote UI-C: hay un entorno abierto en el estudio → Artefactos le cede todo el panel (barra superior + chat + lienzo). */
const [envOpen, setEnvOpen] = createSignal(false)
export { envOpen, setEnvOpen }

export const [envControls,setEnvControls] = createSignal(null)
export const [envPrivate,setEnvPrivate] = createSignal(false)

export const [envSidebar, setEnvSidebar] = createSignal(null)
