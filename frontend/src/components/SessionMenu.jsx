import { toast } from './Toaster.jsx'
/**
 * SessionMenu.jsx — menú de la sesión de Code (CODE-09): Abrir en…, Renombrar, Bifurcar, Transcripción, Vista, Estilo, Archivar y Eliminar.
 * Reglas: bifurcar copia hasta un mensaje y obliga a ELEGIR carpeta (misma, otra o worktree nuevo); archivar avisa si hay cambios sin guardar;
 * eliminar o archivar NUNCA borra la carpeta ni el worktree; el estilo solo cambia el tono, no los permisos.
 */
import { For, Show, createSignal, lazy } from 'solid-js'
import { Portal } from 'solid-js/web'
import axios from 'axios'
const ItemMenu = lazy(() => import('./ItemMenu.jsx'))          // 13-dic (rendimiento): solo al abrir el menú
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { saveTextFile } from '../services/download.js'
import { conversations, activeConvId, deleteConversation, archiveConversation, forkConversation, sessionTranscript, setConversationView, setConversationStyle } from '../stores/chat.js'
import { setCodeCfg } from '../stores/agent.js'
import { pluginStyles } from '../stores/pluginstyles.js'
import { isPluginStyle, approvedIds } from '../services/pluginstyles.js'
import { menuItems, archiveWarning, effectiveView, normalizeStyle, VIEWS, OUTPUT_STYLES } from '../services/sessionmenu.js'

export default function SessionMenu(props) {
  const conv = () => conversations().find(c => c.id === activeConvId())
  const [anchor, setAnchor] = createSignal(null)
  const [dlg, setDlg] = createSignal(null)           // {kind, ...}
  const [err, setErr] = createSignal('')
  const [note, setNote] = createSignal('')
  const fid = () => conv()?.code?.folderId || ''

  const label = (it) => t('sess.m_' + it.id)
  const subLabel = (it, s) => (it.id === 'open' ? t('sess.open_' + s) : it.id === 'view' ? t('sess.view_' + s) : isPluginStyle(s) ? (pluginStyles().find(x => x.id === s)?.label || s) : t('sess.style_' + s))
  const items = () => menuItems(conv(), [...approvedIds(pluginStyles())]).map(it => ({
    id: it.id, label: label(it), danger: it.danger, disabled: it.disabled,
    ...(it.sub ? { sub: it.sub.map(s => ({ id: s, label: (it.id === 'view' && conv()?.view === s) || (it.id === 'style' && (conv()?.outputStyle || 'normal') === s) ? '✓ ' + subLabel(it, s) : subLabel(it, s), disabled: it.id === 'view' && s === 'reasoning' && effectiveView('reasoning', conv()?.messages) !== 'reasoning' })) } : {}),
  }))

  async function pick(id, sub) {
    setAnchor(null); setErr(''); setNote('')
    const c = conv(); if (!c) return
    if (id === 'open' && sub) {
      try { await axios.post('/api/files/open-in', { path: '.', app: sub, folder: fid() }) } catch (e) { setNote(errorMessage(e)) }
    } else if (id === 'rename') props.onRename?.()
    else if (id === 'view' && sub) setConversationView(c.id, sub)
    else if (id === 'style' && sub) setConversationStyle(c.id, normalizeStyle(sub))
    else if (id === 'fork') setDlg({ kind: 'fork', index: c.messages.length - 1, choice: '', name: '', folders: await loadFolders() })
    else if (id === 'transcript') setDlg({ kind: 'transcript', view: effectiveView(c.view, c.messages) })
    else if (id === 'archive') {
      let st = null
      if (fid()) { try { st = (await axios.get(`/api/code/folders/${fid()}/git`)).data } catch { /* sin git: no hay cambios que avisar */ } }
      const w = archiveWarning(st)
      if (w.needsConfirm) setDlg({ kind: 'archive', count: w.count }); else archiveConversation(c.id)
    } else if (id === 'delete') setDlg({ kind: 'delete' })
  }
  async function loadFolders() { try { return ((await axios.get('/api/code/folders')).data.folders || []).filter(x => !x.thread) } catch { return [] } }

  async function doFork() {
    const d = dlg(); if (!d?.choice) return
    try {
      let folderId = d.choice === 'same' ? fid() : d.choice === 'worktree' ? '' : d.choice
      if (d.choice === 'worktree') folderId = (await axios.post(`/api/code/folders/${fid()}/worktrees`, { name: d.name.trim() })).data.id
      const f = await forkConversation(conv().id, d.index, { folderId })
      if (f?.code) setCodeCfg(f.code)
      setDlg(null)
    } catch (e) { setErr(errorMessage(e)) }
  }
  async function doTranscript() {
    const d = dlg()
    try {
      const r = await sessionTranscript(conv().id, d.view)
      const s = await saveTextFile(r.filename, r.markdown, 'text/markdown;charset=utf-8')
      if (s.ok) toast.success(s.path ? `${t('sess.saved')}: ${s.path}` : t('sess.saved'))
      else toast.error(t('sess.save_failed'))
      setDlg(null)
    } catch (e) { setErr(errorMessage(e)) }
  }
  const userMsgs = () => (conv()?.messages || []).map((m, i) => ({ m, i })).filter(x => x.m.role === 'user')
  const snip = (m) => String(m.content || '').replace(/\s+/g, ' ').slice(0, 60)
  const canFork = () => { const d = dlg(); return d?.choice && (d.choice !== 'worktree' || d.name.trim()) }

  return (
    <Show when={conv()?.kind === 'code'}>
      <button class="crumb-more" data-testid="session-menu-btn" aria-haspopup="menu" aria-label={t('sess.menu')} title={t('sess.menu')}
        onClick={(e) => setAnchor(e.currentTarget.getBoundingClientRect())}>⋯</button>
      <Show when={anchor()}><ItemMenu anchor={anchor()} items={items()} onPick={pick} onClose={() => setAnchor(null)} /></Show>
      <Show when={note()}><span class="code-note" role="status" data-testid="session-note">{note()}</span></Show>
      <Show when={dlg()}>
        <Portal>
          <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) setDlg(null) }} onKeyDown={(e) => { if (e.key === 'Escape') setDlg(null) }}>
            <div class="sheet conv-sheet" role="dialog" aria-modal="true" data-testid={`session-dlg-${dlg().kind}`}>
              <h2 class="sheet-title">{t('sess.d_' + dlg().kind)}</h2>
              <p class="sheet-sub">{conv()?.title}</p>
              <Show when={dlg().kind === 'fork'}>
                <label class="conv-folder"><span>{t('sess.fork_from')}</span>
                  <select data-testid="fork-index" value={String(dlg().index)} onChange={(e) => setDlg({ ...dlg(), index: Number(e.currentTarget.value) })}>
                    <For each={userMsgs()}>{(x) => <option value={String(x.i + (conv().messages[x.i + 1] ? 1 : 0))}>#{x.i + 1} {snip(x.m)}</option>}</For>
                  </select></label>
                <p class="sheet-note">{t('sess.fork_redact')}</p>
                <fieldset class="conv-folder" role="radiogroup" aria-label={t('sess.fork_where')}><legend>{t('sess.fork_where')}</legend>
                  <label><input type="radio" name="fk" data-testid="fork-same" checked={dlg().choice === 'same'} onChange={() => setDlg({ ...dlg(), choice: 'same' })} /> {t('sess.fork_same')}</label>
                  <label><input type="radio" name="fk" data-testid="fork-worktree" checked={dlg().choice === 'worktree'} onChange={() => setDlg({ ...dlg(), choice: 'worktree' })} /> {t('sess.fork_worktree')}</label>
                  <Show when={dlg().choice === 'worktree'}><input type="text" data-testid="fork-wt-name" placeholder={t('sess.fork_wt_name')} value={dlg().name} onInput={(e) => setDlg({ ...dlg(), name: e.currentTarget.value })} /></Show>
                  <For each={dlg().folders.filter(f => f.id !== fid())}>{(f) => (
                    <label><input type="radio" name="fk" checked={dlg().choice === f.id} onChange={() => setDlg({ ...dlg(), choice: f.id })} /> {f.name || f.path}</label>
                  )}</For>
                </fieldset>
              </Show>
              <Show when={dlg().kind === 'transcript'}>
                <label class="conv-folder"><span>{t('sess.m_view')}</span>
                  <select data-testid="transcript-view" value={dlg().view} onChange={(e) => setDlg({ ...dlg(), view: e.currentTarget.value })}>
                    <For each={VIEWS}>{(v) => <option value={v} disabled={v === 'reasoning' && effectiveView('reasoning', conv()?.messages) !== 'reasoning'}>{t('sess.view_' + v)}</option>}</For>
                  </select></label>
                <p class="sheet-note">{t('sess.fork_redact')}</p>
              </Show>
              <Show when={dlg().kind === 'archive'}><p class="sheet-note" role="alert" data-testid="archive-warning">{t('sess.archive_warn').replace('{n}', dlg().count)}</p></Show>
              <Show when={dlg().kind === 'delete'}><p class="sheet-note" data-testid="delete-note">{t('sess.delete_note')}</p></Show>
              <Show when={err()}><div class="sheet-note" role="alert">{err()}</div></Show>
              <div class="sheet-actions">
                <button class="btn btn-glass" onClick={() => setDlg(null)}>{t('conv.cancel')}</button>
                <Show when={dlg().kind === 'fork'}><button class="btn btn-primary" data-testid="fork-go" disabled={!canFork()} onClick={doFork}>{t('sess.fork_go')}</button></Show>
                <Show when={dlg().kind === 'transcript'}><button class="btn btn-primary" data-testid="transcript-go" onClick={doTranscript}>{t('sess.save')}</button></Show>
                <Show when={dlg().kind === 'archive'}><button class="btn btn-primary" data-testid="archive-go" onClick={() => { archiveConversation(conv().id); setDlg(null) }}>{t('sess.archive_go')}</button></Show>
                <Show when={dlg().kind === 'delete'}><button class="btn btn-primary" data-testid="delete-go" onClick={() => { deleteConversation(conv().id); setDlg(null) }}>{t('sess.delete_go')}</button></Show>
              </div>
            </div>
          </div>
        </Portal>
      </Show>
    </Show>
  )
}
