/**
 * EmptyStart.jsx — cómo empieza cada entorno: nada en el lienzo y cuatro muestras nuestras para arrancar. Las miniaturas se pintan con el
 * contenido real de la muestra; elegir una la pone en el artefacto (una revisión, se puede deshacer).
 * props: a, thumb(content) opcional (el entorno pinta la suya), strip (fila pequeña, para documento y hoja), title, onDone().
 */
import { createResource, createSignal, For, Show } from 'solid-js'
import { t, lang } from '../../stores/i18n.js'
import { emitRevision } from './artcollab.js'
import { untitled } from './cochatRuntime.js'
import { useEnv } from './envcontext.js'
import { ta } from './art2Text.js'
import Thumb from './Thumb.jsx'

const cache = new Map()
async function load([type, l]) {
  const key = type + l
  if (!cache.has(key)) {
    const r = await fetch(`/api/art2/samples?type=${type}&lang=${l}`)
    if (!r.ok) return []
    cache.set(key, (await r.json()).samples || [])
  }
  return cache.get(key)
}

export default function EmptyStart(p) {
  const env = useEnv()
  const [samples] = createResource(() => [p.a.type, lang()], load)
  const [busy, setBusy] = createSignal('')
  const use = async (id) => {
    if (busy()) return
    setBusy(id)
    try {
      const r = await fetch(`/api/art2/${encodeURIComponent(p.a.id)}/sample`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, lang: lang(), rename: untitled(p.a) }) })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`)
      env.setNote(''); emitRevision(d, 'user'); p.onDone?.(d)
    } catch (e) { env.setNote(String(e.message || e)) } finally { setBusy('') }
  }
  return (
    <section class="ax-start" classList={{ strip: p.strip }} aria-label={ta('gen.start')} data-testid="env-start">
      <Show when={!p.strip}><h2>{ta('gen.empty')}</h2><p>{ta('gen.start')}</p></Show>
      <ul>
        <For each={samples() || []}>{(m, i) => (
          <li style={{ '--i': i() }}>
            <button type="button" class="ax-sample" disabled={!!busy()} aria-busy={busy() === m.id} onClick={() => use(m.id)} data-sample={m.id}>
              <span class="ax-sample-v" aria-hidden="true">{p.thumb ? p.thumb(m.content) : <Thumb type={p.a.type} content={m.content} />}</span>
              <span class="ax-sample-n">{ta(`sample.${p.a.type}.${m.id}`)}</span>
            </button>
          </li>
        )}</For>
      </ul>
      <Show when={p.action}><button type="button" class="ax-btn" onClick={p.onAction}>{p.action}</button></Show>
      <Show when={samples.error}><p role="alert">{t('uic.empty_data')}</p></Show>
    </section>
  )
}
