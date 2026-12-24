import { onNotice } from '../services/notice.js'
/** LiveRegion.jsx — PMN-028: UNA región aria-live educada y UNA urgente para toda la app. Anuncia hitos resumidos de la ejecución del agente
 * (inicio, cada N pasos, fin, error), aprobaciones pendientes con la acción exacta y su resolución. Nunca anuncia tokens del texto generado.
 * No roba el foco; solo lo devuelve a su sitio al resolver una aprobación si se perdió. */
import { createSignal, createEffect, on, onMount, onCleanup } from 'solid-js'
import { tp as t } from '../services/pmnText.js'
import { agentRun } from '../stores/agent.js'
import { runMilestones, createAnnouncer, onAnnounce, format, focusAfterApproval } from '../services/announce.js'

export default function LiveRegion() {
  const [polite, setPolite] = createSignal('')
  const [urgent, setUrgent] = createSignal('')
  const ann = createAnnouncer()
  let prev = agentRun()
  let origin = null
  const say = ({ level, text, key, vars }) => {
    const set = level === 'assertive' ? setUrgent : setPolite
    const txt = text ?? format(t(key), vars)
    set('')                                                  // vaciar primero: el mismo texto dos veces se vuelve a leer
    setTimeout(() => set(txt), 50)
  }
  const emit = (items) => items.forEach(say)
  createEffect(on(agentRun, (next) => {
    const had = (prev?.approvals || []).length
    if (!had && (next?.approvals || []).length) origin = document.activeElement
    for (const it of runMilestones(prev, next)) emit(ann.push(it))
    if (had && !(next?.approvals || []).length) {
      const el = focusAfterApproval({ origin, active: document.activeElement, body: document.body, fallback: document.querySelector('[data-pmn-focus-home], textarea') })
      origin = null
      setTimeout(() => el?.focus?.(), 0)
    }
    prev = next
  }, { defer: true }))
  onMount(() => {
    onCleanup(onNotice(say))
    const iv = setInterval(() => emit(ann.flush()), 1000)
    const off = onAnnounce((it) => emit(ann.push(it)))
    onCleanup(() => { clearInterval(iv); off() })
  })
  return (
    <div class="pmn-sr-only" data-testid="live-region">
      <div role="status" aria-live="polite" aria-atomic="true" data-testid="live-polite">{polite()}</div>
      <div role="alert" aria-live="assertive" aria-atomic="true" data-testid="live-assertive">{urgent()}</div>
    </div>
  )
}
