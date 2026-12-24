/** NextStepChips.jsx — NEW-02: propuestas de siguiente paso (deterministas, backend core/next_step.py).
 * Se piden al terminar cada respuesta. Aceptar NO ejecuta: el backend valida que siga vigente y la petición se envía como mensaje,
 * así la acción pasa por la autorización normal del agente. Descartar o ignorar no hace nada; «silenciar» apaga ese disparador. */
import { For, Show, createEffect, createSignal } from 'solid-js'
import { t } from '../stores/i18n.js'

const H = { 'Content-Type': 'application/json' }
const j = (u, m, b) => fetch(u, { method: m || 'GET', headers: H, body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => null)
const base = (p) => String(p || '').split(/[\\/]/).pop()

export default function NextStepChips(props) {
  const [items, setItems] = createSignal([])
  const load = () => { const c = props.conv(); if (!c) return setItems([]); j('/api/next-step?conv=' + encodeURIComponent(c)).then(r => setItems(r?.items || [])) }
  createEffect(() => { if (!props.streaming()) load() })
  const label = (it) => t('ns.' + it.trigger) + ' ' + base(it.operation?.args?.path)
  const drop = (id) => setItems(items().filter(x => x.id !== id))
  const accept = async (it) => { drop(it.id); const r = await j(`/api/next-step/${it.id}/accept`, 'POST', { conv: props.conv() }); if (r && !r.error_key) props.onAccept(label(it) + ': ' + it.operation.args.path) }
  const mute = (it) => { drop(it.id); j('/api/next-step/prefs', 'PUT', { mute: { trigger: it.trigger } }) }
  return (
    <Show when={!props.streaming() && items().length}>
      <div class="sug-row" role="group" aria-label={t('ns.title')}>
        <For each={items()}>{(it) => <span>
          <button class="sug-chip" title={t('ns.cost') + ': ' + it.cost} onClick={() => accept(it)}>{label(it)}</button>
          <button class="btn btn-glass" aria-label={t('ns.dismiss')} onClick={() => { drop(it.id); j(`/api/next-step/${it.id}/dismiss`, 'POST') }}>×</button>
          <button class="btn btn-glass" onClick={() => mute(it)}>{t('ns.mute')}</button>
        </span>}</For>
      </div>
    </Show>
  )
}
