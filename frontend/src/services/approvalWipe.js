// approvalWipe.js — una aprobación aparece con el barrido de píxeles. Con `id`, una sola vez por petición aunque la tarjeta se vuelva a montar.
import { pixelWipe } from './pixelWipe.js'

const seen = new Set()

/** Para usar como ref: `ref={(el) => approvalWipe(el, id)}`. El padre del elemento tiene que estar posicionado. */
export function approvalWipe(el, id) {
  if (id != null) {
    if (seen.has(id)) return
    seen.add(id)
    if (seen.size > 200) seen.delete(seen.values().next().value)
  }
  queueMicrotask(() => { if (el.isConnected) pixelWipe(el, { key: id ?? '' }) })   // ya insertada y aún sin pintar: no se ve entera antes
}
