/**
 * DataProfile.jsx — qué hay en el archivo: filas, columnas con su rango, avisos de calidad y el panel de partida que permite.
 * Lo mide el servidor con consultas de solo lectura; aquí no se interpreta el archivo. props: source, sheet, onUse(widgets) opcional
 */
import { createResource, For, Show } from 'solid-js'
import { lang } from '../../stores/i18n.js'
import { ta } from '../shared/art2Text.js'
import { call } from '../studio/studio.js'

const ICON = { number: '#', date: '◷', bool: '✓', text: 'A' }

export default function DataProfile(p) {
  const [res] = createResource(() => [p.source, p.sheet], ([source, sheet]) => call('/data/profile', { source, ...(sheet ? { sheet } : {}) }).catch((e) => ({ error: String(e.message || e) })))
  const num = (v) => (typeof v === 'number' ? v.toLocaleString(lang(), { maximumFractionDigits: 2 }) : v)
  const range = (c) => (c.min == null ? '' : c.min === c.max ? num(c.min) : `${num(c.min)} – ${num(c.max)}`)
  return (
    <section class="data-prof" data-testid="data-profile" aria-busy={res.loading}>
      <Show when={!res.loading} fallback={<p class="ax-note">{ta('art2.util_busy')}</p>}>
        <Show when={!res().error} fallback={<p class="ax-note" role="alert">{res().error}</p>}>
          <p class="data-prof-n"><b>{num(res().rows)}</b> {ta('st.dt_rows')} · <b>{res().total_columns}</b> {ta('st.dt_cols')}</p>
          <ul><For each={res().columns}>{(c) => <li><span class="data-prof-k" data-kind={c.kind} aria-hidden="true">{ICON[c.kind] || 'A'}</span><span class="ax-trunc">{c.name}</span><small>{range(c)}</small></li>}</For></ul>
          <For each={res().warnings}>{(w) => <p class="ax-note warn">{ta(`st.dq_${w.code}`, { ...w, count: num(w.count) })}</p>}</For>
          <Show when={p.onUse && res().suggested?.length}><button type="button" class="ax-btn main" data-testid="data-suggested" onClick={() => p.onUse(res().suggested)}>{ta('st.dt_use')}</button></Show>
        </Show>
      </Show>
    </section>
  )
}
