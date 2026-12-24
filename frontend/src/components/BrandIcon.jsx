/** BrandIcon.jsx — logo local de un conector/CLI (UI-01); sin logo disponible, monograma. Nunca carga nada de la red. */
import { Show } from 'solid-js'
import { brandPath, monogram, VIEWBOX } from '../services/brands.js'

export default function BrandIcon(props) {
  const d = () => brandPath(props.id)
  return (
    <Show when={d()} fallback={<span class="brand-mono" aria-hidden="true" data-brand="mono">{monogram(props.name || props.id)}</span>}>
      <svg class="brand-svg" viewBox={VIEWBOX} width="22" height="22" fill="currentColor" aria-hidden="true" data-brand={props.id}><path d={d()} /></svg>
    </Show>
  )
}
