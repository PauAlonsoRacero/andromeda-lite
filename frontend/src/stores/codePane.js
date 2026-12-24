/**
 * codePane.js — Panel derecho de Andromeda Code: UN panel, plegado por defecto. Lo abre y lo pliega un solo botón de la barra
 * superior; dentro se elige qué ver (Terminal, Archivos…) y CodePanel lo pinta. Aquí vive el estado compartido (abierto,
 * pestañas, ancho); solo el ancho se guarda.
 */
import { createSignal } from 'solid-js'
import { closePane, PANEL_DEFAULT } from '../services/codeLayout.js'

const WIDTH_KEY = 'andromeda.code.panel.w'

function readLS(k, d) { try { const v = JSON.parse(localStorage.getItem(k)); return v ?? d } catch { return d } }
function writeLS(k, v) { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* sin almacenamiento */ } }

export const [panePinned, setPanePinned] = createSignal([])
export const [paneDismissed, setPaneDismissed] = createSignal([])
export const [paneTab, setPaneTab] = createSignal(null)
export const [paneWidth, setPaneWidthSignal] = createSignal(+readLS(WIDTH_KEY, PANEL_DEFAULT) || PANEL_DEFAULT)
// Pestañas visibles ahora (las calcula CodePanel con el contenido real); la cabecera las usa para marcar sus iconos.
export const [paneVisible, setPaneVisible] = createSignal([])

// ¿Está desplegado? Que haya contenido (cambios, tareas…) NO lo abre: se avisa con un punto en el botón (paneNews).
export const [paneOpen, setPaneOpenSignal] = createSignal(false)
export const [paneNews, setPaneNews] = createSignal(false)
// El resumen (hilos, contexto y lista de paneles) es lo primero al desplegar.
export const [paneHome, setPaneHome] = createSignal(true)
export function goPaneHome() { setPaneMax(false); setPaneHome(true) }
export function pickPaneTab(k) { setPaneTab(k); setPaneHome(false) }
export function setPaneOpen(v) {
  setPaneOpenSignal(v)
  if (v) setPaneNews(false)
  else setPaneMax(false)
}
export const toggleCodeDock = () => setPaneOpen(!paneOpen())

function apply(next) {
  setPanePinned(next.pinned)
  setPaneDismissed(next.dismissed)
  setPaneTab(next.tab)
}

/** Abre un panel y despliega el lateral: desde su lista, un aviso, la paleta o el selector de entorno. */
export function openCodePane(k) {
  apply({ pinned: panePinned().includes(k) ? panePinned() : [...panePinned(), k], dismissed: paneDismissed().filter(x => x !== k), tab: k })
  setPaneHome(false)
  setPaneOpen(true)
}

/** X de la cabecera del panel: cierra esa pestaña; al cerrar la última, el lateral se pliega. */
export function closeCodePane(k) {
  if (paneVisible().length <= 1) { setPaneOpen(false); setPaneHome(true) }
  apply(closePane({ pinned: panePinned(), dismissed: paneDismissed(), tab: paneTab() }, k))
}

export function setPaneWidth(w) { setPaneWidthSignal(w); writeLS(WIDTH_KEY, w) }

// UI-A: «ampliar» el panel (ocupa toda el área de Code; la conversación se oculta hasta reducirlo). No se persiste.
export const [paneMax, setPaneMax] = createSignal(false)
export function togglePaneMax() { setPaneMax(v => !v) }

export function resetCodePanels() {
  setPanePinned([]);setPaneDismissed([]);setPaneTab(null);setPaneNews(false);setPaneOpen(false);setPaneHome(true)
}
