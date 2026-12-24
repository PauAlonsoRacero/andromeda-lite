/**
 * ConvertDialog.jsx — Convierte una conversación de chat en chat de Code o al revés.
 * Antes de confirmar lista TODO lo que cambia (historial, agente, carpeta, proyecto, deshacer) y, al pasar a Code, pide la carpeta.
 */
import { For, Show, createSignal, onMount } from 'solid-js'
import { Portal } from 'solid-js/web'
import axios from 'axios'
import { convertId, closeConvert } from '../stores/convert.js'
import { conversations, convertConversation, loadConversation } from '../stores/chat.js'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { kindOf, convertPlan } from '../services/convKind.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { pickFolder } from '../widgets/codeMode.js'

export default function ConvertDialog(props) {
  const conv = () => conversations().find(c => c.id === convertId())
  const to = () => (kindOf(conv()) === 'code' ? 'chat' : 'code')
  const plan = () => convertPlan(conv(), to())
  const [folders, setFolders] = createSignal([])
  const [folder, setFolder] = createSignal(codeCfg().folderId || '')
  const [err, setErr] = createSignal('')
  onMount(async () => {
    try {
      const f = ((await axios.get('/api/code/folders')).data.folders || []).filter(x => !x.thread)
      setFolders(f)
      if (!f.some(x => x.id === folder())) setFolder(conv()?.prevCode?.folderId && f.some(x => x.id === conv().prevCode.folderId) ? conv().prevCode.folderId : (f[0]?.id || ''))
    } catch (e) { setErr(errorMessage(e)) }
  })
  const [pathDraft, setPathDraft] = createSignal('')
  // Sin carpetas registradas no había forma de convertir: ahora se elige o se escribe la ruta aquí mismo
  async function addFolder(path) {
    try {
      const f = (await axios.post('/api/code/folders', { path })).data
      setFolders([...folders().filter(x => x.id !== f.id), f]); setFolder(f.id); setErr(''); setPathDraft('')
    } catch (e) { setErr(errorMessage(e)) }
  }
  async function browse() {
    const r = await pickFolder(window, async (u) => (await axios.post(u)).data)
    if (r?.path) addFolder(r.path)
  }
  const needs = () => plan().needsFolder
  const blocked = () => needs() && !folder()
  function confirm() {
    const c = conv(); if (!c) return
    const target = to()                       // `to()` depende del tipo actual: se fija antes de convertir
    try {
      const code = target === 'code' ? { ...(c.prevCode || {}), ...(folder() ? { folderId: folder() } : {}), permission: c.prevCode?.permission || codeCfg().permission, profile: c.prevCode?.profile ?? codeCfg().profile } : null
      const next = convertConversation(c.id, target, code)
      if (next && target === 'code') setCodeCfg(next.code)
      loadConversation(c.id)
      props.go?.(target)
      closeConvert()
    } catch (e) { setErr(e.message === 'code_needs_folder' ? t('conv.no_folders') : errorMessage(e)) }
  }
  return (
    <Show when={conv() && plan().ok}>
      <Portal>
        <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) closeConvert() }} onKeyDown={(e) => { if (e.key === 'Escape') closeConvert() }}>
          <div class="sheet conv-sheet" role="dialog" aria-modal="true" aria-labelledby="conv-title">
            <h2 id="conv-title" class="sheet-title">{to() === 'code' ? t('conv.title_to_code') : t('conv.title_to_chat')}</h2>
            <p class="sheet-sub">{conv().title}</p>
            <ul class="conv-list">
              <For each={plan().keys}>{(k) => <li>{t('conv.' + k)}</li>}</For>
            </ul>
            <Show when={needs()}>
              <label class="conv-folder">
                <span>{t('conv.folder')}</span>
                <Show when={folders().length} fallback={<em class="conv-none">{t('conv.no_folders')}</em>}>
                  <select value={folder()} onChange={(e) => setFolder(e.currentTarget.value)}>
                    <For each={folders()}>{(f) => <option value={f.id}>{f.name || f.path}</option>}</For>
                  </select>
                </Show>
              </label>
              <div class="conv-add">
                <button class="btn btn-glass" onClick={browse}>{t('conv.browse')}</button>
                <input type="text" placeholder={t('code.path_ph')} aria-label={t('code.path_ph')} value={pathDraft()} onInput={(e) => setPathDraft(e.currentTarget.value)}
                  onKeyDown={(e) => e.key === 'Enter' && pathDraft().trim() && addFolder(pathDraft().trim())} />
                <button class="btn btn-glass" disabled={!pathDraft().trim()} onClick={() => addFolder(pathDraft().trim())}>{t('code.add')}</button>
              </div>
            </Show>
            <Show when={err()}><div class="sheet-note" role="alert">{err()}</div></Show>
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={closeConvert}>{t('conv.cancel')}</button>
              <button class="btn btn-primary" disabled={blocked()} onClick={confirm}>{to() === 'code' ? t('conv.go_code') : t('conv.go_chat')}</button>
            </div>
          </div>
        </div>
      </Portal>
    </Show>
  )
}
