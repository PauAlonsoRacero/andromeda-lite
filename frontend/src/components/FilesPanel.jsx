import ItemMenu from './ItemMenu.jsx'
/**
 * FilesPanel.jsx — PANE-04 + UI-B: archivos de la carpeta de la sesión.
 * - Árbol perezoso con filtro por nombre y búsqueda en contenido; cambios de git marcados (M/A/D/?/R y carpetas con cambios).
 * - Abrir: texto/código con resaltado (vista) y edición con guardado automático y conflicto (VIS-06); markdown renderizado;
 *   imágenes por /fs/raw. Archivos sensibles en solo lectura.
 * - Crear archivo/carpeta, renombrar, borrar (a la papelera de Andromeda, con confirmación en línea): todo pasa por el backend,
 *   que aplica permisos (sensibles, enlaces y `paths.deny_write` de la política del proyecto).
 * - Revelar en Finder, abrir con la app, copiar ruta, y «Añadir al chat» o ARRASTRAR una fila al compositor (inserta «@ruta»).
 * - Sin carpeta o carpeta que ya no existe: CodeFolderNotice.
 */
import { For, Show, createSignal, createMemo, onCleanup, createEffect, on } from 'solid-js'
import '../styles/environments.css'
import { usableFolderId } from '../stores/codeFolders.js'
import { setPendingPrompt } from '../stores/chat.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { renderMarkdown } from '../services/markdown.js'
import SaveIndicator from './SaveIndicator.jsx'
import MdHtml from './MdHtml.jsx'
import Icon from './Icon.jsx'
import CodeFolderNotice from './CodeFolderNotice.jsx'
import { nextSave } from '../services/savestate.js'
import { visibleRows, menuActions, editActions, previewKind, langOf, highlight, gitMarks, validName, joinPath, parentOf, chatRef } from '../services/codefiles.js'

const J = { 'Content-Type': 'application/json' }
const AUTOSAVE_MS = 1200
const fail = async (r, fb = 'pane.files_err') => errorMessage({ response: { status: r?.status, data: await r?.json().catch(() => ({})) } }, fb)

export default function FilesPanel() {
  const fid = () => usableFolderId()
  const api = (tail, qs = '') => `/api/code/folders/${fid()}/fs/${tail}${qs}`
  const [lists, setLists] = createSignal({})
  const [openDirs, setOpenDirs] = createSignal(new Set())
  const [warn, setWarn] = createSignal(null)
  const [q, setQ] = createSignal('')
  const [inContent, setInContent] = createSignal(false)
  const [hits, setHits] = createSignal(null)
  const [doc, setDoc] = createSignal(null)         // {path, hash, readonly, sensitive, binary, too_large, kind}
  const [mode, setMode] = createSignal('view')     // view (resaltado / markdown) | edit
  const [text, setText] = createSignal('')
  const [save, setSave] = createSignal('saved')
  const [compare, setCompare] = createSignal(null)
  const [conflict, setConflict] = createSignal(null)
  const [menu, setMenu] = createSignal(null)
  const [ask, setAsk] = createSignal(null)         // {op: new_file|new_folder|rename|delete, row, value}
  const [marks, setMarks] = createSignal({})
  const [err, setErr] = createSignal('')
  let timer = null
  const ev = (e) => setSave(s => nextSave(s, e))

  async function load(dir = '') {
    try {
      const r = await fetch(api('tree', `?path=${encodeURIComponent(dir)}`))
      if (!r.ok) { setErr(await fail(r)); return }
      const d = await r.json()
      setLists(l => ({ ...l, [dir]: d.entries }))
      if (!dir) setWarn(d.warn)
    } catch { setErr(t('pane.files_err')) }
  }
  async function loadGit() {
    try { const r = await fetch(`/api/code/folders/${fid()}/git`); const d = r.ok ? await r.json() : {}; setMarks(d.repo ? gitMarks(d.files) : {}) } catch { setMarks({}) }
  }
  const reloadAll = async () => { const dirs = ['', ...openDirs()]; for (const d of dirs) await load(d); loadGit() }
  createEffect(on(fid, (f) => { setLists({}); setOpenDirs(new Set()); setDoc(null); setErr(''); setHits(null); if (f) { load(''); loadGit() } }))
  onCleanup(() => clearTimeout(timer))

  async function toggle(row) {
    const s = new Set(openDirs())
    if (s.has(row.path)) s.delete(row.path); else { s.add(row.path); if (!lists()[row.path]) await load(row.path) }
    setOpenDirs(s)
  }
  async function openFile(path) {
    if (save() === 'unsaved') await flush()
    setErr(''); setConflict(null); setCompare(null)
    const kind = previewKind(path)
    if (kind === 'image') { setDoc({ path, kind, readonly: true }); setMode('view'); return }
    const r = await fetch(api('read', `?path=${encodeURIComponent(path)}`))
    if (!r.ok) { setErr(await fail(r)); return }
    const d = await r.json()
    setDoc({ ...d, path, kind }); setText(d.content || ''); setSave('saved'); setMode('view')
  }
  async function doSave(force = false) {
    const d = doc(); if (!d || d.readonly || d.binary || d.kind === 'image') return
    clearTimeout(timer); ev('save')
    const r = await fetch(api('write'), { method: 'PUT', headers: J, body: JSON.stringify({ path: d.path, content: text(), base_hash: d.hash, force }) }).catch(() => null)
    if (!r) { ev('error'); return }
    if (r.status === 409) { const c = await r.json(); setConflict(c); ev('conflict'); return }
    if (!r.ok) { ev('error'); setErr(await fail(r, 'pane.files_save_err')); return }
    const ok = await r.json()
    setDoc({ ...d, hash: ok.hash }); setConflict(null); setCompare(null); ev('ok'); loadGit()
  }
  const flush = () => doSave(false)
  function edit(v) {
    setText(v); ev('edit')
    clearTimeout(timer); timer = setTimeout(() => { if (save() === 'unsaved') doSave(false) }, AUTOSAVE_MS)
  }
  function discard() {          // «Descartar lo mío»: se queda con lo que hay en disco
    const c = conflict(); if (!c) return
    setText(c.current); setDoc({ ...doc(), hash: c.hash }); setConflict(null); setCompare(null); ev('discard')
  }
  const showCompare = () => setCompare({ server: (conflict()?.current || '').split('\n'), mine: text().split('\n') })

  async function runSearch() {
    const s = q().trim()
    if (!s) { setHits(null); return }
    const r = await fetch(api('search', `?q=${encodeURIComponent(s)}&content=${inContent()}`))
    if (r.ok) setHits(await r.json())
  }
  const toChat = (path) => { setPendingPrompt(chatRef(path)); window.dispatchEvent(new CustomEvent('andromeda:go-chat')) }
  async function act(row, id) {
    setMenu(null)
    if (id === 'copy_path') { try { await navigator.clipboard.writeText(row.path) } catch { /* */ } return }
    if (id === 'chat') { toChat(row.path); return }
    if (['rename', 'delete', 'new_file', 'new_folder'].includes(id)) { setAsk({ op: id, row, value: id === 'rename' ? row.name : '' }); return }
    const r = await fetch('/api/files/open-in', { method: 'POST', headers: J, body: JSON.stringify({ path: row.path, app: id, folder: fid() }) }).catch(() => null)
    if (!r?.ok) setErr(await fail(r))
  }
  async function confirmAsk() {
    const a = ask(); if (!a) return
    const name = String(a.value || '').trim()
    if (a.op !== 'delete' && !validName(name)) return
    const base = a.row.type === 'dir' ? a.row.path : parentOf(a.row.path)
    const req = a.op === 'delete' ? ['delete', { path: a.row.path, confirm: true }]
      : a.op === 'rename' ? ['rename', { path: a.row.path, to: joinPath(parentOf(a.row.path), name) }]
        : a.op === 'new_folder' ? ['mkdir', { path: joinPath(base, name) }] : null
    let r
    if (req) r = await fetch(api(req[0]), { method: 'POST', headers: J, body: JSON.stringify(req[1]) }).catch(() => null)
    else r = await fetch(api('write'), { method: 'PUT', headers: J, body: JSON.stringify({ path: joinPath(base, name), content: '', base_hash: '' }) }).catch(() => null)
    if (!r?.ok) { setErr(await fail(r)); return }
    setAsk(null); setErr('')
    if (a.op === 'delete' && doc()?.path === a.row.path) setDoc(null)
    if (a.row.type === 'dir' && a.op.startsWith('new')) setOpenDirs(s => new Set([...s, a.row.path]))
    await reloadAll()
    if (a.op === 'new_file') openFile(joinPath(base, name))
  }
  const rows = () => visibleRows(lists(), openDirs())
  const nameFilter = () => q().trim().toLowerCase()
  const shown = () => { const f = nameFilter(); return hits() ? [] : (f ? rows().filter(r => r.name.toLowerCase().includes(f)) : rows()) }
  const tokens = createMemo(() => (doc() && doc().kind === 'code' ? highlight(text(), langOf(doc().path)) : null))
  const canEdit = () => doc() && !doc().binary && !doc().too_large && doc().kind !== 'image'
  const rootRow = { path: '', name: '', type: 'dir' }

  return (
    <div class="fp-panel" onClick={() => setMenu(null)}>
      <Show when={fid()} fallback={<CodeFolderNotice />}>
        <Show when={warn()}><div class="env-note warn" role="alert"><Icon name="warning" size={13} />{t('pane.files_warn_' + warn())}</div></Show>
        <div class="env-bar" role="toolbar" aria-label={t('pane.tab_files')}>
          <input class="env-url" type="search" value={q()} placeholder={t('pane.files_filter')} aria-label={t('pane.files_filter')} onInput={(e) => { setQ(e.currentTarget.value); if (!e.currentTarget.value) setHits(null) }}
            onKeyDown={(e) => { if (e.key === 'Enter') runSearch() }} />
          <label class="env-check"><input type="checkbox" checked={inContent()} onChange={(e) => setInContent(e.currentTarget.checked)} /> {t('pane.files_in_content')}</label>
          <button class="env-ib" aria-label={t('ui.new_file')} title={t('ui.new_file')} onClick={() => act(rootRow, 'new_file')}><Icon name="file" size={14} /></button>
          <button class="env-ib" aria-label={t('ui.new_folder')} title={t('ui.new_folder')} onClick={() => act(rootRow, 'new_folder')}><Icon name="folder" size={14} /></button>
          <button class="env-ib" aria-label={t('common.refresh')} title={t('common.refresh')} onClick={reloadAll}><Icon name="refresh" size={14} /></button>
        </div>
        <Show when={ask()}>
          <form class="env-note" classList={{ warn: ask().op === 'delete' }} role="dialog" aria-label={t(ask().op === 'delete' ? 'common.delete' : 'ui.' + ask().op.replace('rename', 'new_file'))}
            onSubmit={(e) => { e.preventDefault(); confirmAsk() }}>
            <Show when={ask().op === 'delete'} fallback={
              <input class="env-url" value={ask().value} ref={(el) => setTimeout(() => { el.focus(); el.select() }, 0)} aria-label={ask().op === 'rename' ? t('sess.m_rename') : t('ui.' + ask().op)}
                placeholder={ask().op === 'rename' ? t('sess.m_rename') : t('ui.' + ask().op)} onInput={(e) => setAsk({ ...ask(), value: e.currentTarget.value })}
                onKeyDown={(e) => { if (e.key === 'Escape') setAsk(null) }} />}>
              <Icon name="trash" size={13} /><span>{t('ui.confirm_del').replace('{n}', ask().row.path)}</span>
            </Show>
            <button class="btn btn-glass" type="submit" disabled={ask().op !== 'delete' && !validName(ask().value)}>{ask().op === 'delete' ? t('common.delete') : t('common.save')}</button>
            <button class="btn btn-ghost" type="button" onClick={() => setAsk(null)}>{t('common.cancel')}</button>
          </form>
        </Show>
        <Show when={err()}><div class="env-note warn" role="alert"><Icon name="warning" size={13} />{err()}<button class="btn btn-ghost" onClick={() => { setErr(''); reloadAll() }}>{t('err.retry')}</button></div></Show>
        <div class="fp-body">
          <div class="fp-tree" role="tree" aria-label={t('pane.tab_files')}>
            <Show when={hits()}>
              <For each={hits().hits} fallback={<div class="env-empty sm">{t('pane.files_no_hits')}</div>}>{(h) => (
                <button class="fp-row fp-hit" role="treeitem" onClick={() => openFile(h.path)}>{h.path}<Show when={h.line}><span class="fp-line">:{h.line}</span></Show><Show when={h.text}><span class="fp-snip">{h.text}</span></Show></button>
              )}</For>
              <Show when={hits().truncated}><div class="env-foot">{t('pane.files_truncated')}</div></Show>
            </Show>
            <For each={shown()}>{(r) => (
              <button class="fp-row" classList={{ sel: doc()?.path === r.path, dim: r.skipped }} role="treeitem" aria-expanded={r.type === 'dir' ? r.open : undefined}
                style={{ 'padding-left': (8 + r.depth * 14) + 'px' }} draggable="true" data-git={marks()[r.path] || undefined}
                onDragStart={(e) => { e.dataTransfer.setData('text/plain', chatRef(r.path)); e.dataTransfer.effectAllowed = 'copy' }}
                onClick={() => (r.type === 'dir' ? toggle(r) : openFile(r.path))}
                onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); setMenu({ row: r, x: e.clientX, y: e.clientY }) }}
                onKeyDown={(e) => { if (e.key === 'F2') act(r, 'rename'); if ((e.key === 'Delete' || (e.key === 'Backspace' && e.metaKey))) act(r, 'delete') }}>
                <Icon name={r.type === 'dir' ? (r.open ? 'chevronDown' : 'chevron') : 'file'} size={12} />
                <span class="fp-name">{r.name}</span>
                <Show when={r.sensitive}><Icon name="eye" size={11} label={t('pane.files_readonly')} /></Show>
                <Show when={marks()[r.path]}><i class="fp-git" data-k={marks()[r.path]}>{marks()[r.path] === 'dir' ? '' : marks()[r.path]}</i></Show>
              </button>
            )}</For>
          </div>
          <div class="fp-editor">
            <Show when={doc()} fallback={<div class="env-empty"><Icon name="file" size={24} /><span>{t('pane.files_pick')}</span></div>}>
              <div class="fp-head"><span class="fp-path" title={doc().path}>{doc().path}</span>
                <Show when={canEdit()}>
                  <Show when={doc().kind !== 'text' && !doc().readonly}>
                    <button class="env-ib" aria-pressed={mode() === 'edit'} aria-label={mode() === 'edit' ? t('pd.preview') : t('plan.edit')} title={mode() === 'edit' ? t('pd.preview') : t('plan.edit')}
                      onClick={() => setMode(m => (m === 'edit' ? 'view' : 'edit'))}><Icon name={mode() === 'edit' ? 'eye' : 'pencil'} size={13} /></button>
                  </Show>
                  <SaveIndicator state={save()} onOverwrite={() => doSave(true)} onDiscard={discard} onCompare={showCompare} compare={compare()} />
                </Show>
                <button class="env-ib" aria-label={t('ui.to_chat')} title={t('ui.to_chat')} onClick={() => toChat(doc().path)}><Icon name="comment" size={13} /></button>
                <button class="env-ib" aria-label={t('pane.files_m_reveal')} title={t('pane.files_m_reveal')} onClick={() => act(doc(), 'reveal')}><Icon name="folder" size={13} /></button>
              </div>
              <Show when={doc().binary}><div class="env-empty sm">{t('pane.files_binary')}</div></Show>
              <Show when={doc().too_large}><div class="env-empty sm">{t('pane.files_too_large')}</div></Show>
              <Show when={doc().readonly && doc().kind !== 'image'}><div class="env-foot">{t('pane.files_readonly')}</div></Show>
              <Show when={doc().kind === 'image'}>
                <div class="fp-img"><img src={api('raw', `?path=${encodeURIComponent(doc().path)}`)} alt={doc().path} /></div>
              </Show>
              <Show when={canEdit()}>
                <Show when={mode() === 'view' && doc().kind === 'markdown'}><div class="fp-md"><MdHtml html={renderMarkdown(text())} /></div></Show>
                <Show when={mode() === 'view' && doc().kind === 'code'}>
                  <pre class="fp-code" tabindex="0" aria-label={doc().path} onDblClick={() => !doc().readonly && setMode('edit')}><For each={tokens()}>{(k) => (k.c ? <span class={`tk-${k.c}`}>{k.t}</span> : k.t)}</For></pre>
                </Show>
                <Show when={mode() === 'edit' || doc().kind === 'text'}>
                  <textarea class="fp-text" spellcheck={false} value={text()} readOnly={!!doc().readonly} aria-label={doc().path}
                    onInput={(e) => edit(e.currentTarget.value)} onBlur={() => { if (save() === 'unsaved') doSave(false) }} />
                </Show>
              </Show>
            </Show>
          </div>
        </div>
        <Show when={menu()}>
          <ItemMenu kind="files" label={t('pane.tab_files')} placement="bottom-start"
            anchor={new DOMRect(menu().x,menu().y,0,0)}
            items={[...menuActions(menu().row), ...editActions(menu().row)].map(a=>({
              id:a.id,danger:a.id==='delete',
              label:a.id === 'rename' ? t('sess.m_rename') : a.id === 'delete' ? t('common.delete') : a.id === 'chat' ? t('ui.to_chat') : a.id.startsWith('new_') ? t('ui.' + a.id) : t('pane.files_m_' + a.id)
            }))}
            onClose={()=>setMenu(null)} onPick={id=>act(menu().row,id)} />
        </Show>
      </Show>
    </div>
  )
}
