import { autoUpdate, computePosition, flip, hide, offset, shift, size } from '@floating-ui/dom'

// Tanto los botones como el clic secundario pueden servir de ancla.
export function followAnchor(anchor, panel, placement = 'bottom-end', gap = 6) {
  const reference = anchor.getBoundingClientRect ? anchor : { getBoundingClientRect: () => anchor }
  let generation = 0
  panel.style.visibility = 'hidden'
  panel.style.inset = '0 auto auto 0'
  panel.style.position = 'fixed'
  const stop = autoUpdate(reference, panel, async () => {
    const current = ++generation
    const { x, y, placement: finalPlacement, middlewareData } = await computePosition(reference, panel, {
      strategy: 'fixed', placement,
      middleware: [
        offset(gap), flip({ padding: 8 }), shift({ padding: 8 }),
        size({ padding: 8, apply({ availableHeight, availableWidth }) {
          if (current !== generation || !panel.isConnected) return
          panel.style.maxWidth = Math.max(0, availableWidth) + 'px'
          panel.style.maxHeight = Math.max(0, availableHeight) + 'px'
        } }),
        // A context click can be a zero-size virtual rectangle.
        anchor.nodeType === 1 && hide({ strategy: 'referenceHidden' }),
      ],
    })
    if (current !== generation || !panel.isConnected) return
    const snap = n => Math.round(n * devicePixelRatio) / devicePixelRatio
    panel.style.translate = `${snap(x)}px ${snap(y)}px`
    const [side, align] = finalPlacement.split('-')
    const edge = { top:'bottom', bottom:'top', left:'right', right:'left' }[side]
    const axis = align === 'start' ? '0%' : align === 'end' ? '100%' : '50%'
    const origin = side === 'top' || side === 'bottom' ? axis + ' ' + edge : edge + ' ' + axis
    panel.style.setProperty('--transform-origin', origin)
    panel.style.transformOrigin = origin
    panel.style.visibility = middlewareData.hide?.referenceHidden ? 'hidden' : 'visible'
  })
  return () => {
    generation++
    stop()
  }
}
