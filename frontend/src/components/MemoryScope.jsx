import { toast } from './Toaster.jsx'
/** MemoryScope.jsx — PMN-005/006: chip de política de memoria, interruptor «leer memoria global» por proyecto y promoción a global
 * con vista previa y confirmación. Solo muestra y pide; el servidor decide el ámbito (memory/scope_policy.py, memory/policy.py). */
import { createSignal, For, Show, onMount } from 'solid-js'
import { tp as t } from '../services/pmnText.js'
import { MEMORY_MODES, memoryMode, setMemoryMode } from '../stores/memorymode.js'

const J = { 'Content-Type': 'application/json' }
const call = async (u, method = 'GET', body) => {
  try {
    const r = await fetch(u, { method, headers: J, body: body === undefined ? undefined : JSON.stringify(body) })
    return { ok: r.ok, d: await r.json().catch(() => ({})) }
  } catch { return { ok: false, d: {} } }
}

export function MemoryModeChip() {
  return (
    <label class="pj-hint" data-testid="mem-mode">
      <span>{t('pmn.mm_title')} </span>
      <select class="g-input" value={memoryMode()} onChange={(e) => setMemoryMode(e.currentTarget.value)} aria-label={t('pmn.mm_title')}>
        <For each={MEMORY_MODES}>{(m) => <option value={m}>{t(`pmn.mm_${m}`)}</option>}</For>
      </select>
      <div class="pj-hint">{t(`pmn.mm_${memoryMode()}_d`)}</div>
    </label>
  )
}

export function ScopeToggle(p) {
  const [on, setOn] = createSignal(true)
  const [msg, setMsg] = createSignal('')
  const url = () => `/api/memory-review/scope/${encodeURIComponent(p.pid)}`
  onMount(async () => { const { ok, d } = await call(url()); if (ok && typeof d.read_global === 'boolean') setOn(d.read_global) })
  const change = async (v) => {
    const { ok, d } = await call(url(), 'PUT', { read_global: v })
    if (ok) { setOn(d.read_global); setMsg('') } else setMsg(t('pmn.scope_err'))
  }
  return (
    <div class="pj-hint" data-testid="scope-toggle">
      <label><input type="checkbox" checked={on()} onChange={(e) => change(e.currentTarget.checked)} /> {t('pmn.scope_read_global')}</label>
      <div>{t(on() ? 'pmn.scope_on_d' : 'pmn.scope_off_d')}</div>
      <Show when={msg()}><div role="alert" class="pj-err">{msg()}</div></Show>
    </div>
  )
}

export function PromoteButton(p) {
  const [pv, setPv] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const open = async () => {
    const { ok, d } = await call(`/api/memory-review/promote/${encodeURIComponent(p.id)}`)
    if (ok) { setPv(d); setMsg('') } else setMsg(t('pmn.scope_err'))
  }
  const confirm = async () => {
    const { ok } = await call(`/api/memory-review/promote/${encodeURIComponent(p.id)}`, 'POST', { confirm: true })
    if (ok) toast.success(t('pmn.promote_done')); else setMsg(t('pmn.scope_err')); setPv(null); if (ok) p.onDone?.()
  }
  return (
    <span>
      <button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={open}>{t('pmn.promote')}</button>
      <Show when={msg()}><span role="status"> {msg()}</span></Show>
      <Show when={pv()}>
        <div class="pj-hint" role="group" aria-label={t('pmn.promote')} data-testid="promote-preview">
          <div>{t('pmn.promote_body')}</div>
          <blockquote>{pv().text}</blockquote>
          <Show when={pv().already_promoted}><div>{t('pmn.promote_already')}</div></Show>
          <button class="btn btn-glass" onClick={confirm}>{t('pmn.promote_confirm')}</button>{' '}
          <button class="btn btn-ghost" onClick={() => setPv(null)}>{t('pmn.promote_cancel')}</button>
        </div>
      </Show>
    </span>
  )
}
