/**
 * ImportWizard.jsx — ECO-06: asistente para traer a Andromeda lo que ya tienes en otras herramientas.
 * Pasos: origen (detectado, carpeta o ZIP) → revisión (tabla con estado) → confirmación → informe (con «Deshacer»).
 * Cancelable en cada paso (el ZIP temporal se borra). Muestra SIEMPRE qué queda desactivado, en cuarentena u omitido.
 * Previsualizar no escribe nada; importar exige la huella de lo revisado. Nada se activa solo: activar las skills es una casilla.
 */
import { createSignal, createMemo, For, Show, onMount } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { closeImportWizard } from '../stores/importwizard.js'
import { notifyChange } from '../stores/events.js'
import { STATUS_ORDER, groupByStatus, offItems, canImport, nextStep, prevStep, applyBody, statusKey, kindKey, toBase64 } from '../services/importflow.js'

const J = { 'Content-Type': 'application/json' }
const MAX_ZIP = 20 * 1024 * 1024

async function api(url, method = 'GET', body) {
  const r = await fetch(url, { method, headers: J, body: body ? JSON.stringify(body) : undefined })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : t('imp.error'))
  return j
}

export default function ImportWizard() {
  const [step, setStep] = createSignal('origin')
  const [cands, setCands] = createSignal([])
  const [path, setPath] = createSignal('')
  const [origin, setOrigin] = createSignal({})
  const [rep, setRep] = createSignal(null)
  const [activate, setActivate] = createSignal(false)
  const [done, setDone] = createSignal(null)
  const [reverted, setReverted] = createSignal(false)
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const groups = createMemo(() => groupByStatus(rep()?.items))
  const off = createMemo(() => offItems(rep()?.items))

  onMount(async () => { try { setCands((await api('/api/imports/detect')).candidates || []) } catch { /* sin sugerencias */ } })

  async function run(fn) {
    setBusy(true); setErr('')
    try { await fn() } catch (x) { setErr(x?.message || t('imp.error')) }
    setBusy(false)
  }
  const review = (p) => run(async () => {
    const r = await api('/api/imports/preview', 'POST', { path: p })
    setOrigin({ path: p }); setRep(r); setStep('review')
  })
  const pickZip = (e) => {
    const f = e.target.files?.[0]; e.target.value = ''
    if (!f) return
    if (f.size > MAX_ZIP) { setErr(t('imp.zip_big')); return }
    run(async () => {
      const j = await api('/api/imports/zip', 'POST', { zip_base64: toBase64(await f.arrayBuffer()) })
      setOrigin({ zipId: j.zip_id }); setRep(j.preview); setStep('review')
    })
  }
  const cancel = async () => {
    if (origin().zipId && !done()) { try { await api('/api/imports/zip/' + origin().zipId, 'DELETE') } catch { /* ya no estaba */ } }
    closeImportWizard()
  }
  const back = () => {
    if (step() === 'review' && origin().zipId) api('/api/imports/zip/' + origin().zipId, 'DELETE').catch(() => {})
    if (prevStep(step()) === 'origin') { setRep(null); setOrigin({}) }
    setStep(prevStep(step())); setErr('')
  }
  const doImport = () => run(async () => {
    const j = await api('/api/imports/apply', 'POST', applyBody(origin(), rep(), activate()))
    setDone(j); setStep('done'); notifyChange('plugins'); notifyChange('skills')
  })
  const undo = () => run(async () => {
    await api(`/api/imports/${done().import_id}/revert`, 'POST')
    setReverted(true); notifyChange('plugins'); notifyChange('skills')
  })

  return (
    <Portal>
      <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget && step() !== 'done') cancel(); else if (e.target === e.currentTarget) closeImportWizard() }}>
        <div class="sheet imp-sheet" role="dialog" aria-modal="true" aria-labelledby="imp-title">
          <h2 id="imp-title" class="sheet-title">{t('imp.title')}</h2>
          <ol class="imp-steps" aria-label={t('imp.steps')}>
            <For each={['origin', 'review', 'confirm', 'done']}>{(s, i) => <li classList={{ on: step() === s }} aria-current={step() === s ? 'step' : undefined}>{i() + 1}. {t('imp.s_' + s)}</li>}</For>
          </ol>

          <Show when={step() === 'origin'}>
            <p class="sheet-sub">{t('imp.intro')}</p>
            <Show when={cands().length} fallback={<div class="sheet-note">{t('imp.none_detected')}</div>}>
              <div class="imp-sec">{t('imp.detected')}</div>
              <For each={cands()}>{(c) => (
                <button class="imp-cand" disabled={busy()} onClick={() => review(c.path)}>
                  <code>{c.path}</code><span>{c.counts.safe + c.counts.disabled} · {c.sources.join(', ')}</span>
                </button>)}
              </For>
            </Show>
            <div class="imp-sec">{t('imp.or_path')}</div>
            <div class="imp-path">
              <input type="text" value={path()} onInput={(e) => setPath(e.currentTarget.value)} placeholder={t('imp.path_ph')} aria-label={t('imp.path_ph')} />
              <button class="btn btn-glass" disabled={busy() || !path().trim()} onClick={() => review(path().trim())}>{busy() ? t('imp.checking') : t('imp.review')}</button>
            </div>
            <label class="btn btn-glass sheet-pick">
              {t('imp.upload_zip')}
              <input type="file" accept=".zip,application/zip" style="display:none" onChange={pickZip} disabled={busy()} />
            </label>
            <div class="sheet-note">{t('imp.no_web')}</div>
          </Show>

          <Show when={step() === 'review' && rep()}>
            <div class="imp-counts" role="status">
              <For each={STATUS_ORDER}>{(s) => <span class={`imp-badge st-${s}`}>{t(statusKey(s))}: {rep().counts[s] || 0}</span>}</For>
            </div>
            <div class="imp-tablewrap">
              <table class="imp-table">
                <thead><tr><th>{t('imp.col_item')}</th><th>{t('imp.col_kind')}</th><th>{t('imp.col_state')}</th></tr></thead>
                <tbody>
                  <For each={STATUS_ORDER.flatMap((s) => groups()[s])}>{(it) => (
                    <tr>
                      <td><b>{it.name}</b><Show when={it.reason}><div class="imp-why">{it.reason}</div></Show></td>
                      <td>{t(kindKey(it.kind))}</td>
                      <td><span class={`imp-badge st-${it.status}`}>{t(statusKey(it.status))}</span></td>
                    </tr>)}
                  </For>
                </tbody>
              </table>
            </div>
            <Show when={off().length}>
              <div class="imp-off" role="note"><b>{t('imp.off_title')}</b> {t('imp.off_note')} ({off().length})</div>
            </Show>
          </Show>

          <Show when={step() === 'confirm' && rep()}>
            <div class="sheet-card">
              <div class="sheet-kv"><span>{t('imp.st_safe')}</span><b>{rep().counts.safe}</b></div>
              <div class="sheet-kv"><span>{t('imp.st_disabled')}</span><b>{rep().counts.disabled}</b></div>
              <div class="sheet-kv"><span>{t('imp.st_quarantine')}</span><b>{rep().counts.quarantine}</b></div>
              <div class="sheet-kv"><span>{t('imp.st_omitted')}</span><b>{rep().counts.omitted}</b></div>
            </div>
            <p class="sheet-sub">{t('imp.confirm_text')}</p>
            <label class="imp-check"><input type="checkbox" checked={activate()} onChange={(e) => setActivate(e.currentTarget.checked)} /> {t('imp.activate')}</label>
            <div class="imp-off" role="note"><b>{t('imp.off_title')}</b> {t('imp.off_note')} ({off().length})</div>
          </Show>

          <Show when={step() === 'done' && done()}>
            <div class="sheet-card" role="status">
              <div class="sheet-kv"><span>{reverted() ? t('imp.reverted') : done().already ? t('imp.already') : t('imp.done')}</span><b>{done().plugin_id || '—'}</b></div>
              <div class="sheet-kv"><span>{t('imp.activated')}</span><b>{done().activated && !reverted() ? t('imp.yes') : t('imp.no')}</b></div>
            </div>
            <Show when={!reverted()}>
              <div class="imp-off" role="note"><b>{t('imp.off_title')}</b> {t('imp.off_note')} ({off().length})</div>
              <div class="sheet-note">{t('imp.sync_note')}</div>
            </Show>
          </Show>

          <Show when={err()}><div class="sheet-err" role="alert">{err()}</div></Show>
          <div class="sheet-actions">
            <Show when={step() !== 'done'}><button class="btn btn-glass" onClick={cancel} disabled={busy()}>{t('imp.cancel')}</button></Show>
            <Show when={step() === 'review' || step() === 'confirm'}><button class="btn btn-glass" onClick={back} disabled={busy()}>{t('imp.back')}</button></Show>
            <Show when={step() === 'review'}><button class="btn btn-primary" disabled={busy() || !canImport(rep())} onClick={() => setStep(nextStep('review'))}>{t('imp.continue')}</button></Show>
            <Show when={step() === 'confirm'}><button class="btn btn-primary" disabled={busy()} onClick={doImport}>{busy() ? t('imp.importing') : t('imp.import_safe')}</button></Show>
            <Show when={step() === 'done' && !reverted()}><button class="btn btn-glass" disabled={busy()} onClick={undo}>{t('imp.revert')}</button></Show>
            <Show when={step() === 'done'}><button class="btn btn-primary" onClick={closeImportWizard}>{t('imp.close')}</button></Show>
          </div>
        </div>
      </div>
    </Portal>
  )
}
