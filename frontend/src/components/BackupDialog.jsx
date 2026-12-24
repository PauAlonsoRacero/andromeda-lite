/**
 * BackupDialog.jsx — Importar una copia (.zip) con vista previa antes de tocar nada.
 *
 * Flujo: elegir archivo → /api/backup/inspect (verifica sumas y enseña qué es nuevo)
 * → el usuario confirma → /api/backup/restore (fusiona; guarda antes tu estado actual).
 * También acepta el .json de la 1.1, que sigue yendo por el camino antiguo.
 */
import { createSignal, For, Show } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { importConversations } from '../stores/chat.js'
import { restoreSummary, fmtBytes } from '../services/format.js'

const JSON_HDR = { 'Content-Type': 'application/json' }

export default function BackupDialog(props) {
  const [rep, setRep] = createSignal(null)       // informe de inspect
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const [withProfile, setWithProfile] = createSignal(false)
  const [withSettings, setWithSettings] = createSignal(false)
  const [done, setDone] = createSignal(null)
  const [file, setFile] = createSignal(null)
  const [needPass, setNeedPass] = createSignal(false)      // CORE-09: copia cifrada
  const [pass, setPass] = createSignal('')
  const [uploaded, setUploaded] = createSignal('')          // nombre con el que quedó guardada al subirla

  async function pick(e) {
    const f = e.target.files?.[0]; e.target.value = ''
    if (!f) return
    setErr(''); setRep(null); setDone(null); setFile(f)
    if (f.name.toLowerCase().endsWith('.json')) {          // copia de la 1.1: sin vista previa de ficheros
      setBusy(true)
      try {
        const r = await importConversations(await f.text())
        setDone({ legacy: true, conversations: r.conversations, memories: r.memories })
      } catch (x) { setErr(x?.message || t('bk.error')) }
      setBusy(false); return
    }
    setBusy(true)
    try {
      const fd = new FormData(); fd.append('file', f)
      const r = await fetch('/api/backup/inspect', { method: 'POST', body: fd })
      const j = await r.json().catch(() => ({}))
      if (j.needs_password) { setUploaded(j.name || ''); setNeedPass(true); setBusy(false); return }
      if (!r.ok || j.ok === false) throw new Error(j.error || j.detail || t('bk.error'))
      setRep(j)
    } catch (x) { setErr(x?.message || t('bk.error')) }
    setBusy(false)
  }

  async function unlock() {
    setBusy(true); setErr('')
    try {
      const r = await fetch('/api/backup/inspect', { method: 'POST', headers: JSON_HDR,
        body: JSON.stringify({ name: uploaded(), password: pass() }) })
      const j = await r.json().catch(() => ({}))
      if (!r.ok || j.ok === false) throw new Error(j.error || j.detail || t('bk.bad_password'))
      setRep(j); setNeedPass(false)
    } catch (x) { setErr(x?.message || t('bk.bad_password')) }
    setBusy(false)
  }

  async function restore() {
    setBusy(true); setErr('')
    try {
      const r = await fetch('/api/backup/restore', { method: 'POST', headers: JSON_HDR,
        body: JSON.stringify({ name: rep().name, profile: withProfile(), settings: withSettings(), password: pass() || undefined }) })
      const j = await r.json().catch(() => ({}))
      if (!r.ok || j.ok === false) throw new Error(j.error || j.detail || t('bk.error'))
      setDone(j); setRep(null)
    } catch (x) { setErr(x?.message || t('bk.error')) }
    setBusy(false)
  }

  return (
    <Portal>
      <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) props.onClose() }}>
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="bk-title">
          <h2 id="bk-title" class="sheet-title">{t('bk.title')}</h2>
          <p class="sheet-sub">{t('bk.intro')}</p>

          <Show when={needPass() && !rep()}>
            <div class="sheet-card">
              <div class="sheet-note">{t('bk.encrypted_ask')}</div>
              <input type="password" class="input" autocomplete="current-password" aria-label={t('bk.password')}
                     placeholder={t('bk.password')} value={pass()} onInput={(e) => setPass(e.target.value)}
                     onKeyDown={(e) => { if (e.key === 'Enter') unlock() }} />
            </div>
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={() => { setNeedPass(false); setPass(''); setFile(null) }} disabled={busy()}>{t('bk.back')}</button>
              <button class="btn btn-primary" onClick={unlock} disabled={busy() || !pass()}>{t('bk.unlock')}</button>
            </div>
          </Show>

          <Show when={!rep() && !done() && !needPass()}>
            <label class="btn btn-glass sheet-pick">
              {busy() ? t('bk.checking') : t('bk.choose')}
              <input type="file" accept=".zip,.enc,application/zip,application/json,.json" style="display:none" onChange={pick} disabled={busy()} />
            </label>
          </Show>

          <Show when={rep()}>
            <div class="sheet-card">
              <div class="sheet-kv"><span>{t('bk.file')}</span><b>{file()?.name} · {fmtBytes(file()?.size)}</b></div>
              <div class="sheet-kv"><span>{t('bk.created')}</span><b>{rep().created_at || '—'}{rep().app_version ? ` · v${rep().app_version}` : ''}</b></div>
              <For each={restoreSummary(rep())}>{(r) => (
                <div class="sheet-kv"><span>{t(`bk.${r.k}`)}</span><b>{r.n} {t('bk.new_of')} {r.of}</b></div>
              )}</For>
              <Show when={rep().memories?.duplicadas}><div class="sheet-note">{rep().memories.duplicadas} {t('bk.dupes')}</div></Show>
              <Show when={rep().encrypted}><div class="sheet-note">{t('bk.encrypted')}</div></Show>
              <For each={rep().warnings || []}>{(w) => <div class="sheet-note">⚠ {w}</div>}</For>
              <Show when={rep().profile}>
                <label class="sheet-check"><input type="checkbox" checked={withProfile()} onChange={(e) => setWithProfile(e.target.checked)} /> {t('bk.with_profile')}</label>
              </Show>
              <Show when={rep().settings}>
                <label class="sheet-check"><input type="checkbox" checked={withSettings()} onChange={(e) => setWithSettings(e.target.checked)} /> {t('bk.with_settings')}</label>
              </Show>
              <div class="sheet-note">{t('bk.merge_note')}</div>
            </div>
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={() => { setRep(null); setFile(null) }} disabled={busy()}>{t('bk.back')}</button>
              <button class="btn btn-primary" onClick={restore} disabled={busy()}>{busy() ? t('bk.restoring') : t('bk.restore')}</button>
            </div>
          </Show>

          <Show when={done()}>
            <div class="sheet-card" role="status">
              <div class="sheet-kv"><span>{t('bk.conversations')}</span><b>{done().conversations ?? 0}</b></div>
              <div class="sheet-kv"><span>{t('bk.memories')}</span><b>{done().memories ?? 0}</b></div>
              <Show when={!done().legacy}><div class="sheet-kv"><span>{t('bk.files')}</span><b>{done().files ?? 0}</b></div></Show>
              <Show when={done().safety_copy}><div class="sheet-note">{t('bk.safety')}: {done().safety_copy}</div></Show>
            </div>
          </Show>

          <Show when={err()}><div class="sheet-err" role="alert">{err()}</div></Show>
          <Show when={!rep()}><div class="sheet-actions"><button class="btn btn-glass" onClick={props.onClose}>{t('bk.close')}</button></div></Show>
        </div>
      </div>
    </Portal>
  )
}
