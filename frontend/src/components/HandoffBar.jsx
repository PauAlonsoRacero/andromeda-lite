/** HandoffBar.jsx — NEW-15: cesión del navegador del agente (MCP Playwright) a la persona y vuelta con revalidación.
 * Estados agente → pausa → tú → revisión → agente; si cambió origen, pestaña, formulario, destinatario o importe hay que confirmarlo
 * (las aprobaciones previas ya no valen). Lista lo ya hecho y avisa de acciones con resultado desconocido (no se repiten). */
import { For, Show, createSignal, onMount, onCleanup } from 'solid-js'
import { t } from '../stores/i18n.js'
import { pollWhileVisible } from '../services/poll.js'

const H = { 'Content-Type': 'application/json' }
const call = (a, b) => fetch('/api/browser/handoff' + (a ? '/' + a : ''), { method: a ? 'POST' : 'GET', headers: H, body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => null)

export default function HandoffBar() {
  const [s, setS] = createSignal({ state: 'agent', changes: [], actions: [] })
  const [err, setErr] = createSignal('')
  const go = async (a, b) => { const r = await call(a, b); if (!r) return; if (r.error_key) setErr(r.error_key); else { setErr(''); setS(r) } }
  onMount(() => { go(''); const stop = pollWhileVisible(() => go(''), 5000); onCleanup(stop) })
  return (
    <div class="ho-bar" data-state={s().state} role="status">
      <span>{t('ho.title')}: {t('ho.s_' + s().state)}</span>
      <Show when={s().state === 'agent'}><button class="btn btn-glass" onClick={() => go('pause', { reason: 'user' })}>{t('ho.take')}</button></Show>
      <Show when={s().state === 'paused'}><button class="btn btn-glass" onClick={() => go('take')}>{t('ho.take')}</button></Show>
      <Show when={s().state === 'human'}><button class="btn btn-glass" onClick={() => go('release')}>{t('ho.give')}</button></Show>
      <Show when={s().state === 'revalidating'}>
        <Show when={s().changes.length}><span class="term-err"> {t('ho.changes')}: {s().changes.join(', ')}</span></Show>
        <button class="btn btn-glass" onClick={() => go('resume', { confirm_changes: true })}>{t('ho.confirm')}</button>
      </Show>
      <Show when={['paused', 'human', 'revalidating'].includes(s().state)}><button class="btn btn-glass" onClick={() => go('cancel')}>{t('ho.cancel')}</button></Show>
      <Show when={s().state === 'cancelled'}><button class="btn btn-glass" onClick={() => go('reset')}>{t('ho.reset')}</button></Show>
      <For each={s().actions.filter(a => a.outcome === 'unknown')}>{(a) => <span class="term-err"> {t('ho.unknown')} ({a.tool})</span>}</For>
      <Show when={err()}><span class="term-err" role="alert"> {t(err())}</span></Show>
    </div>
  )
}
