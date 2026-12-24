/** GoalBar.jsx — CC-13: meta de la sesión (`/goal`). Muestra estado, turnos y coste del evaluador; fijar y cancelar.
 * La meta NO cambia permisos: solo hace que el bucle siga hasta que un evaluador sin herramientas la dé por cumplida o se agote el tope. */
import { Show, createSignal, onMount, onCleanup } from 'solid-js'
import { ct } from '../services/cc2Text.js'
import { pollWhileVisible } from '../services/poll.js'

const H = { 'Content-Type': 'application/json' }
const api = (method, conv, body) => fetch('/api/goal' + (method === 'PUT' ? '' : '?conv_id=' + encodeURIComponent(conv)), {
  method, headers: H, body: body ? JSON.stringify(body) : undefined }).then(async (r) => ({ ok: r.ok, ...(await r.json().catch(() => ({}))) })).catch(() => null)

export default function GoalBar(props) {
  const conv = () => props.convId || 'agent'
  const [g, setG] = createSignal(null)
  const [cond, setCond] = createSignal('')
  const [turns, setTurns] = createSignal(8)
  const [err, setErr] = createSignal('')
  const load = async () => { const r = await api('GET', conv()); if (r) setG(r.goal || null) }
  const set = async () => {
    if (!(turns() > 0)) { setErr(ct('goal.need_cap')); return }
    const r = await api('PUT', conv(), { conv_id: conv(), condition: cond(), max_turns: Number(turns()) })
    if (r && r.ok) { setErr(''); setG(r.goal); setCond('') } else setErr(r?.detail || 'error')
  }
  const cancel = async () => { const r = await api('DELETE', conv()); if (r) setG(r.goal || null) }
  onMount(() => { load(); const stop = pollWhileVisible(load, 4000); onCleanup(stop) })
  const active = () => g() && g().state === 'active'
  return (
    <div class="goal-bar" role="status" data-state={g()?.state || 'none'}>
      <Show when={g()} fallback={
        <>
          <input class="input" value={cond()} placeholder={ct('goal.placeholder')} onInput={(e) => setCond(e.currentTarget.value)} />
          <input class="input" type="number" min="1" max="50" value={turns()} title={ct('goal.turns')} onInput={(e) => setTurns(e.currentTarget.value)} style="width:5rem" />
          <button class="btn btn-glass" disabled={!cond().trim()} onClick={set}>{ct('goal.set')}</button>
        </>}>
        <strong>{ct('goal.title')}</strong>: {g().condition} — {ct('goal.s_' + g().state)}
        <Show when={g().max_turns}> ({ct('goal.turn_of', { n: g().turns, m: g().max_turns })})</Show>
        <Show when={g().tokens}> · {ct('goal.tokens', { n: g().tokens })}</Show>
        <Show when={g().reason && !active()}><span> — {g().reason}</span></Show>
        <Show when={active()} fallback={<button class="btn btn-glass" onClick={() => setG(null)}>OK</button>}>
          <button class="btn btn-glass" onClick={cancel}>{ct('goal.cancel')}</button>
        </Show>
      </Show>
      <Show when={err()}><span class="term-err" role="alert"> {err()}</span></Show>
    </div>
  )
}
