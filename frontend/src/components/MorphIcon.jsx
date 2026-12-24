/**
 * MorphIcon.jsx — icono que se transmuta en vivo según `at()` (posición continua entre `levels`). Escribe el SVG directamente: se
 * repinta en cada fotograma del arrastre y no debe pasar por el ciclo de componentes.
 */
import { createEffect } from 'solid-js'
import { ICON_STROKES } from './OrbitIcon.jsx'
import { dust, energy, morph, prepare, sample } from '../services/iconMorph.js'

const MOTES = 9
let steps                                                   // se calcula una vez, la primera que se abre el menú

export default function MorphIcon(props) {
  const motes = []
  let main, cool, warm, svg
  const still = (level) => ICON_STROKES[level].join('')
  createEffect(() => {
    const at = props.at(), e = energy(at)
    steps ||= prepare(props.levels.map(level => ICON_STROKES[level].map(d => sample(d))))
    main.setAttribute('d', morph(steps, at) || still(props.levels[Math.round(at)]))
    svg.style.setProperty('--e', e.toFixed(3))
    // Dos estelas, un poco antes y un poco después: dan color y sensación de velocidad.
    for (const [line, lag] of [[cool, -.07], [warm, .07]]) line.setAttribute('d', e > .02 ? morph(steps, Math.max(Math.floor(at), Math.min(Math.floor(at) + .999, at + lag))) || '' : '')
    dust(at, MOTES).forEach(([x, y, r, alpha], i) => {
      const s = r * 2.2
      motes[i].setAttribute('transform', `translate(${x.toFixed(2)} ${y.toFixed(2)}) scale(${s.toFixed(2)})`)
      motes[i].style.opacity = alpha.toFixed(3)
    })
  })
  return (
    <svg ref={svg} class="morph-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path ref={cool} class="mi-cool" /><path ref={warm} class="mi-warm" />
      {Array.from({ length: MOTES }, (_, i) => <rect ref={motes[i]} class="mi-mote" x="-.5" y="-.5" width="1" height="1" />)}
      <path ref={main} />
    </svg>
  )
}
