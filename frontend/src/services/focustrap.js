/**
 * focustrap.js — VIS-09: trampa de foco común para TODOS los diálogos modales (`[role=dialog|alertdialog][aria-modal=true]`).
 * - Tab / Mayús+Tab dan la vuelta dentro del diálogo de arriba; el foco no se escapa a la app de detrás.
 * - Al abrirse un diálogo, si el foco está fuera, entra en su primer control (o en el propio diálogo).
 * - Al cerrarse, el foco vuelve a donde estaba antes de abrirlo.
 * Un diálogo que usa Tab para otra cosa lo declara con `data-own-tab` (la paleta de órdenes).
 * Un solo oyente global en lugar de repetir la lógica en cada diálogo; no quita ni cambia el indicador de foco.
 */
export const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), [contenteditable="true"]'
const MODAL = '[role="dialog"][aria-modal="true"], [role="alertdialog"][aria-modal="true"]'

/** Índice del siguiente elemento al pulsar Tab (o Mayús+Tab), dando la vuelta. Puro y probado. */
export function nextIndex(n, current, shift) {
  if (n <= 0) return -1
  if (current < 0) return shift ? n - 1 : 0
  return shift ? (current - 1 + n) % n : (current + 1) % n
}

/** Escape cierra el diálogo de arriba si cuelga de un `.sheet-overlay` (su clic en el fondo ya sabe cerrarlo). Puro y probado.
 *  Los diálogos que gestionan Escape por su cuenta lo marcan con preventDefault (este oyente va en fase de burbuja). */
export function escapeOverlay(e, modal) {
  if (!e || e.key !== 'Escape' || e.defaultPrevented || !modal) return null
  const ov = modal.parentElement
  return ov && ov.classList && ov.classList.contains('sheet-overlay') ? ov : null
}

const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) && getComputedStyle(el).visibility !== 'hidden'
export const focusables = (root) => [...root.querySelectorAll(FOCUSABLE)].filter(visible)
export const topModal = (doc = document) => [...doc.querySelectorAll(MODAL)].filter(visible).pop() || null

export function installFocusTrap(doc = document) {
  if (doc.__andromedaFocusTrap) return doc.__andromedaFocusTrap
  const previos = new WeakMap()
  let abierto = null
  const onKey = (e) => {
    if (e.key !== 'Tab' || e.defaultPrevented) return
    const m = topModal(doc)
    if (!m || m.hasAttribute('data-own-tab')) return          // la paleta usa Tab para «componer»: lo gestiona ella
    const els = focusables(m)
    if (!els.length) { e.preventDefault(); m.focus?.(); return }
    const i = els.indexOf(doc.activeElement)
    const borde = i === -1 || (e.shiftKey ? i === 0 : i === els.length - 1)
    if (borde) { e.preventDefault(); els[nextIndex(els.length, i, e.shiftKey)].focus() }
  }
  const revisar = () => {
    const m = topModal(doc)
    if (m && m !== abierto) {
      if (!previos.has(m)) previos.set(m, doc.activeElement)
      if (!m.contains(doc.activeElement)) {
        const el = focusables(m)[0]
        if (el) el.focus(); else { if (!m.hasAttribute('tabindex')) m.setAttribute('tabindex', '-1'); m.focus() }
      }
    } else if (!m && abierto) {
      const prev = previos.get(abierto)
      if (prev && prev.isConnected && typeof prev.focus === 'function') prev.focus()
    }
    abierto = m
  }
  const onEsc = (e) => { const ov = escapeOverlay(e, topModal(doc)); if (ov) { e.preventDefault(); ov.click() } }
  doc.addEventListener('keydown', onKey, true)
  doc.addEventListener('keydown', onEsc)
  let pend = 0
  const obs = new MutationObserver(() => { cancelAnimationFrame(pend); pend = requestAnimationFrame(revisar) })
  obs.observe(doc.body, { childList: true, subtree: true })
  const api = { revisar, dispose: () => { doc.removeEventListener('keydown', onKey, true); doc.removeEventListener('keydown', onEsc); obs.disconnect(); delete doc.__andromedaFocusTrap } }
  doc.__andromedaFocusTrap = api
  return api
}
