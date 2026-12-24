import { For, Show, createMemo, createSignal, onCleanup, onMount } from 'solid-js'
import { turns, conversations, loadConversation, activeConvId } from '../stores/chat.js'
import { agentRunFor } from '../stores/agent.js'
import { kindOf } from '../services/convKind.js'
import { t } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { projectNames, summarizeTurn } from '../services/activityHub.js'
import './activityHub.css'

function label(phase) {
  if (phase === 'queued') return t('chat.queued')
  if (phase === 'searching') return t('phase.searching')
  if (phase === 'idle') return tp('pmn.hub_activity')
  if (phase === 'done' || phase === 'cancelled') return t('ag.' + phase)
  if (phase === 'failed' || phase === 'approval') return tp('pmn.hub_' + phase)
  return tp('pmn.phase.' + phase)
}

export default function ActivityHub(props) {
  const [open, setOpen] = createSignal(false)
  let root, trigger
  const chats = createMemo(() => {
    const wanted = new Set(turns().map(row => row.id))
    const result = new Map()
    if (wanted.size) for (const c of conversations()) {
      if (wanted.has(c.id)) result.set(c.id, c)
      if (result.size === wanted.size) break
    }
    return result
  })
  const projects = createMemo(() => {
    if (!open()) return new Map()
    try { return projectNames(localStorage) } catch { return new Map() }
  })
  const ids = createMemo(() => turns().filter(r => chats().has(r.id)).map(r => r.id))
  const rows = createMemo(() => new Map(turns().map(row => [row.id, {
    ...summarizeTurn(row, agentRunFor(row.id)), privateChat: row.privateChat
  }])))
  const active = createMemo(() => ids().filter(id => !rows().get(id)?.finished))
  const lead = createMemo(() => {
    const list = active()
    return rows().get(list.find(id => rows().get(id)?.phase === 'approval') || list.find(id => rows().get(id)?.phase !== 'queued') || list[0] || ids().at(-1)) || { phase: 'idle' }
  })
  const closeOutside = e => { if (!root?.contains(e.target)) setOpen(false) }
  const escape = e => {
    if (e.key !== 'Escape' || !open()) return
    e.preventDefault()
    e.stopPropagation()
    setOpen(false)
    trigger?.focus()
  }
  onMount(() => {
    document.addEventListener('keydown', escape, true)
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('focusin', closeOutside)
  })
  onCleanup(() => {
    document.removeEventListener('keydown', escape, true)
    document.removeEventListener('pointerdown', closeOutside)
    document.removeEventListener('focusin', closeOutside)
  })
  function jump(id) {
    const c = chats().get(id)
    if (!c) return
    setOpen(false)
    loadConversation(id)
    props.go(kindOf(c))
    trigger?.focus()
  }
  const visible = () => active().length > 1 || active().some(id => id !== activeConvId() || props.tab !== kindOf(chats().get(id)))
  return (
    <Show when={visible()}><section ref={root} class="turn-hub" classList={{ expanded: open() }} aria-label={tp('pmn.hub_activity')}>
      <button ref={trigger} class="turn-toggle" aria-expanded={open()} aria-controls="turn-list"
        onClick={() => setOpen(v => !v)} title={tp('pmn.hub_activity') + ' · ' + label(lead().phase)}>
        <span class="turn-symbol" data-phase={lead().phase} aria-hidden="true">
          {lead().phase === 'idle' ? <svg width="16" height="16" viewBox="0 0 18 18"><path d="M1 9h4l2-6 4 12 2-6h4" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"/></svg> : lead().phase === 'done' ? '✓' : lead().phase === 'approval' || lead().phase === 'failed' ? '!' : lead().phase === 'cancelled' ? '−' : ''}
        </span>
        <span class="turn-caption" aria-live="polite"><Show keyed when={lead().phase}>{phase => <span>{label(phase)}</span>}</Show></span>
        <Show when={active().length === 1 && lead().total > 0 && lead().phase !== 'approval'}>
          <span class="turn-count">{lead().completed}/{lead().total}</span>
        </Show>
        <Show when={active().length > 1}><b>{active().length}</b></Show>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 4l4 4 4-4" stroke="currentColor" fill="none" stroke-width="1.5"/></svg>
      </button>
      <div id="turn-list" class="turn-list" aria-hidden={!open()} inert={!open() ? true : undefined}>
        <div class="turn-heading">{tp('pmn.hub_activity')} <span>{active().length || ids().length}</span></div>
        <For each={ids()} fallback={<p class="turn-empty">{tp('pmn.hub_empty')}</p>}>{(id, index) => {
          const row = () => rows().get(id) || { finished: true, phase: 'done', privateChat: true }
          const hidden = () => props.incognito() || row().privateChat
          const chat = () => chats().get(id)
          const project = () => !hidden() && projects().get(chat()?.projectId)
          const step = () => row().step
          return <button class="turn-item" style={{ '--order': Math.min(index(), 5) }} onClick={() => jump(id)}
            data-phase={row().phase} title={tp('pmn.hub_return')}>
            <Show when={project()}><small>{project()}</small></Show>
            <strong>{hidden() ? t('incognito.title') : chat()?.title || tp('pmn.hub_return')}</strong>
            <span class="turn-state">{label(row().phase)}
              <Show when={row().total}><span>{row().completed}/{row().total} {t('ag.steps')}</span></Show>
            </span>
            <Show when={!hidden() && step()}><span class="turn-step">{step().key ? tp('pmn.' + step().key) : step().text}</span></Show>
            <Show when={!row().finished}>
              <progress max={row().total || 1} attr:value={row().total ? row().completed : undefined} aria-label={label(row().phase)} />
            </Show>
          </button>
        }}</For>
      </div>
    </section></Show>
  )
}
