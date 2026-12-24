import { t as t17 } from './../stores/i18n.js'
import { toCard } from '../services/cardMotion.js'
import { toast } from './Toaster.jsx'
/**
 * FilePreview.jsx — Panel lateral de vista previa (como el de Claude).
 *
 * Páginas web, imágenes, PDF, Word, Excel y CSV se ven renderizados; el resto
 * de texto, con su contenido. Las páginas web se sirven por su ruta real
 * (/api/files/view/…) para que sus CSS, JS e imágenes relativos funcionen, y
 * el servidor las aísla (CSP sandbox) para que no puedan tocar la app.
 */
import { createSignal, createEffect, Show, For, onCleanup } from 'solid-js'
import axios from 'axios'
import { addDraft } from '../services/draftHistory.js'
import { errorMessage } from '../services/errors.js'
import { Portal } from 'solid-js/web'
import { renderMarkdown } from '../services/markdown.js'
import { previewFile, closePreview, openPreview } from '../stores/preview.js'
import { activeConvId } from '../stores/activeConv.js'
import { t } from '../stores/i18n.js'
import { downloadWorkspaceFile } from '../services/download.js'
import { viewUrl as fileUrl } from '../services/fileCard.js'
import { rawUrl } from '../services/outputActions.js'

const VISUAL = ['html', 'htm', 'svg', 'pdf', 'docx', 'xlsx', 'pptx', 'csv']
const IMAGEN = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp']
// Editables en el panel (Canvas): texto y código del workspace, no documentos binarios ni los de proyecto.
const EDITABLES = ['txt', 'md', 'html', 'htm', 'css', 'js', 'jsx', 'ts', 'tsx', 'json', 'py', 'csv', 'xml', 'yaml', 'yml', 'toml', 'ini', 'sh', 'sql', 'java', 'c', 'cpp', 'h', 'go', 'rs', 'php', 'rb', 'log', 'svg']

const ext = (p) => (p || '').split('.').pop().toLowerCase()
const viewUrl = (f, scripts = false) => fileUrl({ path: f.path, project: f.projectId, folder: f.folder }, { scripts, v: f.t || Date.now() })
const ACTIVA = ['html', 'htm', 'svg']       // 11.1: sin scripts por defecto; el usuario los permite a sabiendas

export default function FilePreview() {
  const [codigo, setCodigo] = createSignal(null)     // texto si se ve como código
  const [cerrando, setCerrando] = createSignal(false)
  const [error, setError] = createSignal('')
  const [scripts, setScripts] = createSignal(false)    // «Permitir scripts»: por archivo, nunca recordado

  // ── Canvas: edición en el propio panel ──────────────────────────────────
  const [editando, setEditando] = createSignal(false)
  const [borrador, setBorrador] = createSignal('')
  const [guardando, setGuardando] = createSignal(false)
  const [confirmar, setConfirmar] = createSignal(false)       // «hay cambios sin guardar» al cerrar
  const [pedir, setPedir] = createSignal('')
  const sucio = () => editando() && borrador() !== codigo()
  const puedeEditar = (f) => codigo() != null && !f.projectId && !f.folder && EDITABLES.includes(ext(f.path))
  const empezar = () => { setBorrador(codigo() ?? ''); setEditando(true); setError('') }
  async function guardar(f) {
    if (guardando()) return false
    const token = generation, content = borrador()
    setGuardando(true); setError('')
    try {
      await axios.post('/api/files/write', { path: f.path, content, overwrite: true })
      if (token !== generation) return false
      setCodigo(content); setPrevious(null); toast.success(t('canvas.saved'))
      return true
    } catch (e) { if (token === generation) setError(errorMessage(e)); return false }
    finally { setGuardando(false) }
  }
  const [proposing, setProposing] = createSignal(false)
  const [previous, setPrevious] = createSignal(null)
  const [drafts, setDrafts] = createSignal([])
  function restoreDraft(text) {
    if (guardando() || proposing() || text === borrador()) return
    setPrevious(borrador())
    setBorrador(text)
  }
  const [versions, setVersions] = createSignal(null)
  let generation = 0
  async function version(f, change) {
    const conv = activeConvId(), token = generation
    if (!conv || !puedeEditar(f) || sucio()) return
    try {
      const r = await axios.get('/api/files/versions/draft', { params: { path: f.path, conv, change } })
      if (token !== generation || conv !== activeConvId() || sucio()) return
      if (change) {
        setBorrador(r.data.draft); setEditando(true); setVersions(null)
      } else setVersions(r.data.versions)
    } catch (e) { if (token === generation) setError(errorMessage(e)) }
  }
  async function pedirCambio(f) {
    const instruction = pedir().trim(), draft = borrador(), token = generation
    if (!instruction || proposing() || guardando()) return
    setProposing(true); setError('')
    try {
      const r = await axios.post('/api/improve/file', { draft, instruction }, { timeout: 100000 })
      if (token !== generation || !editando() || draft !== borrador() || instruction !== pedir().trim()) return
      setDrafts(items => addDraft(items, instruction, draft, r.data.draft))
      setPrevious(draft); setBorrador(r.data.draft); setPedir('')
    } catch (e) { if (token === generation) setError(errorMessage(e)) }
    finally { if (token === generation) setProposing(false) }
  }

  const cargarTexto = async (f) => {
    const token = generation
    try {
      const r = await fetch(rawUrl({ path: f.path, project: f.projectId, folder: f.folder }))
      if (!r.ok) throw new Error(String(r.status))
      const text = await r.text()
      if (token === generation) setCodigo(text)
    } catch { if (token === generation) setError(t('prev.load_error')) }
  }

  createEffect(() => {
    const f = previewFile()
    generation++; setDrafts([]); setBorrador(''); setVersions(null); setPrevious(null); setProposing(false)
    setCodigo(null); setScripts(false); setError(''); setCerrando(false); setEditando(false); setConfirmar(false); setPedir('')
    if (f && !VISUAL.includes(ext(f.path)) && !IMAGEN.includes(ext(f.path))) cargarTexto(f)
  })

  const finishClose = () => {
    const token = generation
    if(toCard(closePreview))return
    setCerrando(true)
    setTimeout(() => { if (token === generation) closePreview() }, 260)
  }
  const cerrar = () => { if (sucio()) { setConfirmar(true); return } finishClose() }
  const cerrarYa = () => { setConfirmar(false); setEditando(false); finishClose() }
  const alTeclado = (e) => { if (e.key === 'Escape' && previewFile()) cerrar() }
  document.addEventListener('keydown', alTeclado)
  onCleanup(() => document.removeEventListener('keydown', alTeclado))

  return (
    <Show when={previewFile()}>
      {(f) => (
        // Portal: se pinta directamente en <body>. Un position:fixed dentro de
        // un contenedor con transform o backdrop-filter queda recortado por él.
        <Portal>
          <div class={`preview-backdrop ${cerrando() ? 'out' : ''}`} onClick={cerrar} />
          <aside class={`preview-panel ${cerrando() ? 'out' : ''}`} role="dialog" aria-label={f().path}>
            <header class="preview-head">
              <Show when={f().siblings?.length > 1}>
                <select aria-label={t17('filepreview.session_files_ui')} disabled={sucio() || guardando()} value={f().path}
                  onChange={e => openPreview(e.currentTarget.value, f().projectId, f().siblings, f().folder)}>
                  {f().siblings.map(path => <option value={path} selected={path === f().path}>{path}</option>)}
                </select>
              </Show>
              <div class="preview-title" title={f().path}>{f().path.split('/').pop()}</div>
              <Show when={['html', 'htm', 'svg'].includes(ext(f().path))}>
                <button class="btn btn-ghost preview-btn"
                        onClick={() => codigo() == null ? cargarTexto(f()) : setCodigo(null)}>
                  {codigo() == null ? t('art.view_code') : t('art.view_page')}
                </button>
              </Show>
              <Show when={puedeEditar(f()) && !editando()}>
                <Show when={activeConvId()}>
                  <button class="btn btn-ghost preview-btn" title={t17('filepreview.conversation_versions_ui')} aria-label={t17('filepreview.conversation_versions_ui')}
                    onClick={() => versions() ? setVersions(null) : version(f())}>↶</button>
                </Show>
                <button class="btn btn-ghost preview-btn" onClick={empezar}>✎ {t('canvas.edit')}</button>
              </Show>
              <Show when={editando()}>
                <button class="btn btn-ghost preview-btn" disabled={!sucio() || guardando()} onClick={() => guardar(f())}>{guardando() ? t('canvas.saving') : t('canvas.save')}</button>
                <button class="btn btn-ghost preview-btn" onClick={() => { setEditando(false); setPrevious(null); setPedir(''); setBorrador('') }}>{sucio() ? t('canvas.discard') : t('canvas.done')}</button>
              </Show>
              <button class="btn btn-ghost preview-btn" aria-label={t('art.download')}
                      onClick={async () => {
                        const r = await downloadWorkspaceFile(f().path, f().projectId, f().folder)
                        if (r.saved) { toast.success(`${t('dl.saved_to')} ${r.saved}`) }
                      }}>⬇</button>
              <button class="btn btn-ghost preview-btn" onClick={cerrar} aria-label={t('prev.close')}>✕</button>
            </header>
            <Show when={versions() && !editando()}>
              <div class="version-picker18">
                {versions().length ? 'Abrir como borrador para revisar antes de guardar' : 'Sin versiones de texto en esta conversación'}
                {versions().map(v => <button class="btn btn-ghost" onClick={() => version(f(), v.id)}>#{v.id} · {new Date(v.ts * 1000).toLocaleString()}</button>)}
              </div>
            </Show>
            <div class="preview-body">
              <Show when={error()}><div class="preview-empty">{error()}</div></Show>
              <Show when={IMAGEN.includes(ext(f().path))}>
                <div class="preview-img"><img src={viewUrl(f())} alt={f().path} /></div>
              </Show>
              <Show when={VISUAL.includes(ext(f().path)) && codigo() == null}>
                <Show when={ACTIVA.includes(ext(f().path)) && !scripts()}>
                  <div class="canvas-confirm" role="note">
                    <span>{t('prev.no_scripts')}</span>
                    <button class="btn btn-ghost preview-btn" onClick={() => setScripts(true)}>{t('prev.allow_scripts')}</button>
                  </div>
                </Show>
                <Show when={ACTIVA.includes(ext(f().path)) && scripts()}>
                  <div class="canvas-confirm" role="note"><span>{t('prev.scripts_on')}</span>
                    <button class="btn btn-ghost preview-btn" onClick={() => setScripts(false)}>{t('prev.block_scripts')}</button></div>
                </Show>
                <iframe class="preview-frame" src={viewUrl(f(), scripts())} title={f().path} sandbox={scripts() ? 'allow-scripts' : ''} />
              </Show>
              <Show when={confirmar()}>
                <div class="canvas-confirm" role="alertdialog" aria-label={t('canvas.unsaved')}>
                  <span>{t('canvas.unsaved')}</span>
                  <button class="btn btn-ghost preview-btn" onClick={async () => { if (await guardar(f())) cerrarYa() }}>{t('canvas.save_close')}</button>
                  <button class="btn btn-ghost preview-btn" onClick={cerrarYa}>{t('canvas.discard')}</button>
                  <button class="btn btn-ghost preview-btn" onClick={() => setConfirmar(false)}>{t('canvas.keep')}</button>
                </div>
              </Show>
              <Show when={editando()}>
                <textarea class="canvas-editor" spellcheck={false} value={borrador()} aria-label={f().path}
                  onInput={e => setBorrador(e.currentTarget.value)}
                  onKeyDown={e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); e.stopPropagation(); guardar(f()) } }} />
                <Show when={previous() !== null}>
                  <button class="btn btn-ghost" onClick={() => { setBorrador(previous()); setPrevious(null) }}>{t17('filepreview.discard_unsaved_proposal_ui')}</button>
                </Show>
                <Show when={drafts().length}>
                  <details class="draft-history19">
                    <summary>{t('desk19.drafts')} ({drafts().length})</summary><div class="disclosure-grid"><div>
                    <For each={drafts()}>{entry => (
                      <div>
                        <span>{entry.instruction}</span>
                        <button class="btn btn-ghost" disabled={proposing() || guardando()} onClick={() => restoreDraft(entry.before)}>{t('desk19.before')}</button>
                        <button class="btn btn-ghost" disabled={proposing() || guardando()} onClick={() => restoreDraft(entry.after)}>{t('desk19.proposal')}</button>
                      </div>
                    )}</For>
                  </div></div></details>
                </Show>
                <div class="canvas-ask">
                  <input type="text" value={pedir()} placeholder={t('canvas.ask_ph')} aria-label={t('canvas.ask_ph')}
                    onInput={e => setPedir(e.currentTarget.value)} onKeyDown={e => { if (e.key === 'Enter') pedirCambio(f()) }} />
                  <button class="btn btn-ghost preview-btn" disabled={!pedir().trim() || proposing() || guardando()} onClick={() => pedirCambio(f())}>{proposing() ? '…' : t('canvas.ask')}</button>
                </div>
              </Show>
              <Show when={codigo() != null && !editando() && ext(f().path) === 'md'}>
                <div class="preview-md" innerHTML={renderMarkdown(codigo())} />
              </Show>
              <Show when={codigo() != null && !editando() && ext(f().path) !== 'md'}>
                <pre class="preview-code">{codigo()}</pre>
              </Show>
            </div>
          </aside>
        </Portal>
      )}
    </Show>
  )
}
