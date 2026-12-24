/**
 * ChatImportDialog.jsx — Importar chats de ChatGPT, Claude o Gemini (C60).
 * Flujo: elegir el .zip/.json de la exportación → vista previa (/api/chats/import?dry_run) → confirmar → importar.
 * Todo se lee en local; nada sale de tu equipo.
 */
import { createSignal, For, Show } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { hydrateConversationsFromBackend } from '../stores/chat.js'
import { fmtBytes } from '../services/format.js'

const JSON_HDR = { 'Content-Type': 'application/json' }
const MAX_BYTES = 100 * 1024 * 1024

function toBase64(buf) {
  let s = ''
  const u = new Uint8Array(buf)
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000))
  return btoa(s)
}

export default function ChatImportDialog(props) {
  const [file, setFile] = createSignal(null)
  const [b64, setB64] = createSignal('')
  const [rep, setRep] = createSignal(null)
  const [done, setDone] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal(false)

  async function call(dry) {
    const r = await fetch(`/api/chats/import?dry_run=${dry}`, { method: 'POST', headers: JSON_HDR, body: JSON.stringify({ file_base64: b64() }) })
    const j = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(j.detail || j.error || t('ci.error'))
    return j
  }

  async function pick(e) {
    const f = e.target.files?.[0]; e.target.value = ''
    if (!f) return
    setErr(''); setRep(null); setDone(null)
    if (f.size > MAX_BYTES) { setErr(t('ci.too_big')); return }
    setBusy(true); setFile(f)
    try { setB64(toBase64(await f.arrayBuffer())); setRep(await call(true)) } catch (x) { setErr(x?.message || t('ci.error')) }
    setBusy(false)
  }

  async function run() {
    setBusy(true); setErr('')
    try { const j = await call(false); await hydrateConversationsFromBackend(); setDone(j); setRep(null) } catch (x) { setErr(x?.message || t('ci.error')) }
    setBusy(false)
  }

  return (
    <Portal>
      <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) props.onClose() }}>
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="ci-title">
          <h2 id="ci-title" class="sheet-title">{t('ci.title')}</h2>
          <p class="sheet-sub">{t('ci.intro')}</p>

          <Show when={!rep() && !done()}>
            <label class="btn btn-glass sheet-pick">
              {busy() ? t('ci.checking') : t('ci.choose')}
              <input type="file" accept=".zip,application/zip,.json,application/json" style="display:none" onChange={pick} disabled={busy()} />
            </label>
          </Show>

          <Show when={rep()}>
            <div class="sheet-card">
              <div class="sheet-kv"><span>{t('bk.file')}</span><b>{file()?.name} · {fmtBytes(file()?.size)}</b></div>
              <div class="sheet-kv"><span>{t('ci.source')}</span><b>{rep().source}</b></div>
              <div class="sheet-kv"><span>{t('ci.found')}</span><b>{rep().found}</b></div>
              <div class="sheet-kv"><span>{t('ci.new')}</span><b>{rep().new}</b></div>
              <div class="sheet-kv"><span>{t('ci.already')}</span><b>{rep().already}</b></div>
              <Show when={rep().skipped}><div class="sheet-kv"><span>{t('ci.skipped')}</span><b>{rep().skipped}</b></div></Show>
              <For each={rep().warnings || []}>{(w) => <div class="sheet-note">⚠ {w}</div>}</For>
            </div>
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={() => { setRep(null); setFile(null) }} disabled={busy()}>{t('bk.back')}</button>
              <button class="btn btn-primary" onClick={run} disabled={busy() || !rep().new}>{busy() ? t('ci.importing') : t('ci.import')}</button>
            </div>
          </Show>

          <Show when={done()}>
            <div class="sheet-card" role="status">
              <div class="sheet-kv"><span>{t('ci.imported')}</span><b>{done().imported}</b></div>
            </div>
          </Show>

          <Show when={err()}><div class="sheet-err" role="alert">{err()}</div></Show>
          <Show when={!rep()}><div class="sheet-actions"><button class="btn btn-glass" onClick={props.onClose}>{t('bk.close')}</button></div></Show>
        </div>
      </div>
    </Portal>
  )
}
