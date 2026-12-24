import { toast } from './Toaster.jsx'
/**
 * DoctorCard.jsx — NEW-67: revisar la instalación y repararla con vista previa. Diagnosticar no cambia nada; cada corrección enseña las
 * operaciones exactas, se aplica solo con «Aplicar» (con la huella mostrada) y se puede deshacer. Nada se borra: lo sustituido se aparta.
 */
import { createSignal, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

const MARK = { ok: '✓', warn: '!', fail: '✗' }

export default function DoctorCard() {
  const [rep, setRep] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [undo, setUndo] = createSignal(null)
  async function check() {
    setMsg('')
    try { setRep((await axios.get('/api/diagnostics/doctor')).data) } catch (e) { setMsg(errorMessage(e)) }
  }
  async function apply(f) {
    try {
      const r = (await axios.post('/api/diagnostics/doctor/apply', { fix: f.id, confirm: f.confirm })).data
      setUndo(r.undo_id); if (f.restart_required) setMsg(t('doc.restart')); else toast.success(t('doc.applied'))
    } catch (e) { setMsg(errorMessage(e)) }
    check()
  }
  async function revert() {
    try { await axios.post('/api/diagnostics/doctor/undo', { undo_id: undo() }); setUndo(null); toast.success(t('doc.undone')) } catch (e) { setMsg(errorMessage(e)) }
    check()
  }
  return (
    <div data-testid="doctor-card">
      <h4 class="section-title sec-h">{t('doc.title')}</h4>
      <p class="section-sub">{t('doc.sub')}</p>
      <div class="sheet-card">
      <button class="btn btn-glass" onClick={check}>{t('doc.check')}</button>
      <Show when={rep()}>
        <For each={rep().checks}>{(c) => <div class="code-gitfile" data-status={c.status}><code>{MARK[c.status]}</code> {c.msg}</div>}</For>
        <For each={rep().fixes}>{(f) => (
          <div class="sheet-card" data-testid="doctor-fix">
            <div>{f.text}</div>
            <For each={f.ops}>{(o) => <div class="code-gitfile"><code>{o.op}</code> {o.src} → {o.dst}</div>}</For>
            <button class="btn btn-glass" onClick={() => apply(f)}>{t('doc.apply')}</button>
          </div>
        )}</For>
        <a class="btn btn-glass" href="/api/diagnostics/doctor/report" target="_blank" rel="noopener">{t('doc.report')}</a>
      </Show>
      <Show when={undo()}><button class="btn btn-glass" onClick={revert}>{t('doc.undo')}</button></Show>
      <Show when={msg()}><div class="sheet-note" role="status">{msg()}</div></Show>
      </div>
    </div>
  )
}
