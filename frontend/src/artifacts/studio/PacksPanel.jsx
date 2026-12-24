/**
 * PacksPanel.jsx — complementos que se descargan solo si se piden: el maquetador Typst, sus paquetes y el detector de imágenes.
 * Sin ellos todo funciona con el motor básico. Aquí solo salen los que se pueden instalar en este equipo. props: close()
 */
import { createResource, createSignal, For, onCleanup, Show } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { ta } from '../shared/art2Text.js'
import { IconBtn } from '../shared/parts.jsx'
import { call, megabytes, usablePacks } from './studio.js'
import './studio.css'

const working = (x) => ['downloading', 'verifying'].includes(x.job?.state)
const here = (x) => ['ready', 'needs_module'].includes(x.state)

export default function PacksPanel(p) {
  const [list, { mutate }] = createResource(() => call('/packs').then((d) => usablePacks(d.packs)))
  const [err, setErr] = createSignal('')
  let timer
  onCleanup(() => clearTimeout(timer))
  const put = (x) => mutate((list() || []).map((y) => (y.id === x.id ? { ...y, ...x } : y)))
  const watch = () => {
    clearTimeout(timer)
    timer = setTimeout(async () => {
      try { mutate(usablePacks((await call('/packs')).packs)) } catch { /* se vuelve a mirar */ }
      if ((list() || []).some((x) => working(x))) watch()
    }, 1200)
  }
  const run = async (x, method) => {
    setErr('')
    try {
      const r = await call(`/packs/${x.id}`, null, { method })
      if (method === 'POST') { put(r); watch() } else mutate(usablePacks((await call('/packs')).packs))
    } catch (e) { setErr(String(e.message || e)) }
  }
  return (
    <aside class="st-side" aria-label={ta('st.pk_title')} data-testid="packs-panel">
      <header><h3>{ta('st.pk_title')}</h3><IconBtn icon="close" label={t('uic.close')} onClick={p.close} /></header>
      <Show when={err()}><p class="ax-note" role="alert">{err()}</p></Show>
      <div class="st-body">
        <ul class="pk-list"><For each={list()}>{(x) => (
          <li data-pack={x.id}>
            <div><b>{x.title}</b><small>{ta(`st.pk_${x.id}`)}</small>
              <small>{x.license} · {megabytes(x.size)} MB</small>
              <Show when={x.job?.error}><small role="alert">{x.job.error}</small></Show>
              <Show when={x.missing?.length && x.state === 'needs_module'}><small>{ta('st.pk_missing', { what: x.missing.join(', ') })}</small></Show></div>
            <Show when={!working(x)} fallback={<progress max="1" value={x.job.total ? x.job.done / x.job.total : undefined} aria-label={ta('st.pk_downloading')} />}>
              <button type="button" class="ax-btn" onClick={() => run(x, here(x) ? 'DELETE' : 'POST')}>{ta(here(x) ? 'st.pk_remove' : 'st.pk_install')}</button>
            </Show>
          </li>
        )}</For></ul>
      </div>
    </aside>
  )
}
