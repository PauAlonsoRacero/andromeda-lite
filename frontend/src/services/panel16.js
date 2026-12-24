export { menuNext } from './menuKeys.js'
import { followAnchor } from './floating.js'
import '../styles/panel16.css'

// The native top layer preserves component ancestry, form owners and editor events.
export function attachPanel(anchor, panel, close, { placement='bottom-start', focus=true, fixed=false }={}) {
  const life = new AbortController()
  const listen = (target, type, fn) => target.addEventListener(type, fn, {capture:true, signal:life.signal})
  const top = !fixed && typeof panel.showPopover === 'function'
  if (top) {
    panel.popover = 'manual'
    panel.showPopover()
  }
  const stop = top ? followAnchor(anchor, panel, placement) : () => {}
  function outside(e) {
    if (e.target.closest?.('#and-choice-list,.choice-search,.choice-pop')) return
    if (!panel.contains(e.target) && !anchor?.contains(e.target)) close()
  }
  listen(document,'pointerdown',outside)
  listen(document,'focusin',outside)
  listen(window,'keydown', e => {
    if (e.key!=='Escape' || e.isComposing || document.getElementById('and-choice-list')) return
    e.preventDefault()
    e.stopPropagation()
    close()
    anchor?.focus({preventScroll:true})
  })
  let frame
  if (focus) {
    frame = requestAnimationFrame(() => {
      if (!panel.isConnected) return
      const first = typeof focus==='function' ? focus() : panel.querySelector('input:not(:disabled),button:not(:disabled),a[href]')
      ;(first || panel).focus({preventScroll:true})
    })
  }
  return () => {
    life.abort()
    cancelAnimationFrame(frame)
    stop()
    if (top && panel.matches(':popover-open')) panel.hidePopover()
  }
}

