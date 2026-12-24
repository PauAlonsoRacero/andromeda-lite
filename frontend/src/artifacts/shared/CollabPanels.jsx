import { toast } from '../../components/Toaster.jsx'
/**
 * CollabPanels.jsx — piezas de la colaboración persona↔agente dentro del marco de los entornos:
 *  - UndoBar: «{actor} cambió N elementos» + «Deshacer este cambio» (ART2-008), con conflicto explicado y «solo lo que no has tocado».
 *  - CommentsPanel: hilos anclados abiertos/resueltos y el interruptor «Para el agente» (ART2-010).
 *  - ShortcutsDialog: atajos por plataforma desde el registro de comandos (ART2-026).
 * Todo el texto sale de art2Text.js (carga bajo demanda). Nada de esto toca el contenido: habla con /api/art/{id}/… (art_collab.py).
 */
import { createSignal, createEffect, For, Show, onMount, onCleanup, untrack } from 'solid-js'
import { ta } from './art2Text.js'
import { getDiff, undoRevision, listComments, createComment, commentAction, emitRevision, conflictItems, createHighlights } from './artcollab.js'
import { shortcutRows, createFocusReturn } from './areas.js'
import { registry } from '../../services/commands.js'
import { t } from '../../stores/i18n.js'
import Icon from '../../components/Icon.jsx'

const HL = createHighlights(6000)
/** Resalta (clase `art2-hl`) los elementos que cambió la revisión: bloques por id y celdas por referencia. Caduca solo. */
export function highlight(keys) {
  HL.mark(keys)
  const apply = () => {
    const on = HL.active()
    document.querySelectorAll('.art2-hl').forEach((e) => { if (!on.has(e.getAttribute('data-bid') || e.getAttribute('data-cell') || '')) e.classList.remove('art2-hl') })
    for (const k of on) document.querySelectorAll(`[data-bid="${CSS.escape(k)}"], [data-cell="${CSS.escape(k)}"]`).forEach((e) => e.classList.add('art2-hl'))
  }
  apply(); setTimeout(apply, 6100)
}

export function UndoBar(p) {
  const [diff, setDiff] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [conf, setConf] = createSignal(null)
  const [dismissed, setDismissed] = createSignal(0)
  createEffect(async () => {
    const rev = p.rev
    if (!rev || p.actor !== 'agent' || rev === dismissed()) { setDiff(null); return }
    try { const d = await getDiff(p.a.id, rev); if (d.changes?.length && d.actor === 'agent') {
      if (d.touched?.length <= 8) highlight(d.touched)                    // al crear todo es nuevo: marcarlo entero no señala nada
      if (untrack(() => p.quiet)) { setDismissed(rev); setDiff(null); return }   // la tarjeta de lo pedido ya lo cuenta y ya ofrece deshacer
      setDiff(d); setMsg(''); setConf(null)
    } else setDiff(null) } catch { setDiff(null) }
  })
  const undo = async (partial = false) => {
    const d = diff(); if (!d) return
    try {
      const r = await undoRevision(p.a.id, d.revision, partial)
      if (r.conflict) { setConf(r.conflict.conflicts || []); return }
      emitRevision(r, 'user'); setConf(null); setDiff(null); toast.success(ta('art2.undo_done'))
    } catch (e) { setMsg(String(e.message || e)) }
  }
  return (
    <Show when={diff() || msg()}>
      <div class="art2-undo" role="status" data-testid="art2-undo">
        <Show when={diff()}>
          <span>{ta('art2.change_banner', { actor: diff().actor, n: diff().changes.length, rev: diff().revision })}</span>
          <button type="button" class="ax-btn" onClick={() => undo(false)}>{ta('art2.undo')}</button>
          <Show when={conf()}>
            <span role="alert">{ta('art2.undo_conflict', { items: conflictItems(conf()) })}</span>
            <button type="button" class="ax-btn" onClick={() => undo(true)}>{ta('art2.undo_partial')}</button>
          </Show>
          <button type="button" class="ax-ib xs" aria-label={ta('art2.dismiss')} title={ta('art2.dismiss')} onClick={() => { setDismissed(diff().revision); setDiff(null) }}><Icon name="close" size={12} /></button>
        </Show>
        <Show when={!diff() && msg()}><span>{msg()}</span></Show>
      </div>
    </Show>
  )
}

export function CommentsPanel(p) {
  const [threads, setThreads] = createSignal([])
  const [tab, setTab] = createSignal('open')
  const [text, setText] = createSignal('')
  const [err, setErr] = createSignal('')
  const load = async () => { try { setThreads((await listComments(p.a.id)).threads || []) } catch (e) { setErr(String(e.message || e)) } }
  onMount(load)
  createEffect(() => { p.a.id; load() })
  const add = async () => {
    const anchor = p.anchor?.(); const tx = text().trim()
    if (!anchor || !tx) return
    try { await createComment(p.a.id, anchor, tx); setText(''); await load() } catch (e) { setErr(String(e.message || e)) }
  }
  const act = async (tid, a, body) => { try { await commentAction(p.a.id, tid, a, body); await load() } catch (e) { setErr(String(e.message || e)) } }
  const shown = () => threads().filter((x) => x.status === tab())
  return (
    <aside class="art2-comments" aria-label={ta('art2.cm_title')} data-testid="art2-comments">
      <h3>{ta('art2.cm_title')}</h3>
      <div role="tablist">
        <button id={`collab-tab-${'open'}`} aria-controls="collab-panel" role="tab" tabindex={tab() === 'open' ? 0 : -1} aria-selected={tab() === 'open'} onClick={() => setTab('open')}>{ta('art2.cm_open')}</button>
        <button id={`collab-tab-${'resolved'}`} aria-controls="collab-panel" role="tab" tabindex={tab() === 'resolved' ? 0 : -1} aria-selected={tab() === 'resolved'} onClick={() => setTab('resolved')}>{ta('art2.cm_resolved')}</button>
      </div>
      <Show when={err()}><p role="alert">{err()}</p></Show>
      <div role="tabpanel" id="collab-panel" aria-labelledby={`collab-tab-${tab()}`} tabindex="0">
      <Show when={shown().length} fallback={<p class="ax-menu-note">{ta('art2.cm_empty')}</p>}>
        <ul>
          <For each={shown()}>{(th) => (
            <li class="art2-thread" classList={{ orphan: th.orphan }}>
              <Show when={th.orphan}><small>{ta('art2.cm_orphan')}</small></Show>
              <For each={th.messages}>{(m) => <p><b>{m.author}</b> {m.text}</p>}</For>
              <label title={ta('art2.cm_for_agent_d')}>
                <input type="checkbox" checked={th.agent} disabled={th.status !== 'open'} onChange={(e) => act(th.id, 'agent', { on: e.currentTarget.checked })} /> {ta('art2.cm_for_agent')}
              </label>
              <button type="button" class="ax-btn" onClick={() => act(th.id, 'status', { status: th.status === 'open' ? 'resolved' : 'open' })}>{th.status === 'open' ? ta('art2.cm_resolve') : ta('art2.cm_reopen')}</button>
              <button type="button" class="ax-btn" onClick={() => act(th.id, 'delete')}>{ta('art2.cm_delete')}</button>
            </li>
          )}</For>
        </ul>
      </Show>
      </div>
      <p class="ax-menu-note">{ta('art2.cm_for_agent_d')}</p>
      <Show when={p.anchor?.()}>
        <textarea rows="2" aria-label={ta('art2.cm_ph')} placeholder={ta('art2.cm_ph')} value={text()} onInput={(e) => setText(e.currentTarget.value)} />
        <button type="button" class="ax-btn" disabled={!text().trim()} onClick={add}>{ta('art2.cm_add')}</button>
      </Show>
    </aside>
  )
}

export function ShortcutsDialog(p) {
  const fr = createFocusReturn()
  let box
  onMount(() => { fr.save(document.activeElement); box?.focus() })
  onCleanup(() => fr.restore(document.querySelector('.ax-canvas [contenteditable], .ax-canvas')))
  const rows = () => shortcutRows(registry)
  return (
    <div class="art2-dialog-wrap">
      <div ref={box} class="art2-dialog" role="dialog" aria-modal="true" aria-label={ta('art2.shortcuts')} tabindex="-1"
        onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); p.onClose() } }}>
        <h2>{ta('art2.shortcuts')}</h2>
        <dl>
          <For each={rows()}>{(r) => <><dt>{r.titleKey.startsWith('art2.') ? ta(r.titleKey) : t(r.titleKey)}</dt><dd><For each={r.keys}>{(k) => <kbd>{k.join(' ')}</kbd>}</For></dd></>}</For>
        </dl>
        <button type="button" class="ax-btn" onClick={p.onClose}>{t('uic.close')}</button>
      </div>
    </div>
  )
}
