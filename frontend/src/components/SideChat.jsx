/**
 * SideChat.jsx — Pregunta lateral mientras el agente trabaja. Solo lectura: no interrumpe ni cambia la tarea
 * y la respuesta no se guarda en la conversación.
 */
import { Show, createSignal } from 'solid-js'
import axios from 'axios'
import { agentRun } from '../stores/agent.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function SideChat() {
  const [open, setOpen] = createSignal(false)
  const [q, setQ] = createSignal('')
  const [a, setA] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  async function ask() {
    const jid = agentRun().jobId
    const question = q().trim()
    if (!jid || !question || busy()) return
    setBusy(true); setA('')
    try {
      setA((await axios.post(`/api/agent/jobs/${jid}/aside`, { question })).data.answer || '')
      setQ('')
    } catch (e) { setA(errorMessage(e)) } finally { setBusy(false) }
  }
  return (
    <div class="aside-box">
      <button class="ag-cancel" aria-expanded={open()} onClick={() => setOpen(v => !v)}>{t('aside.btn')}</button>
      <Show when={open()}>
        <div class="aside-body">
          <div class="sheet-note">{t('aside.note')}</div>
          <input type="text" maxlength="2000" placeholder={t('aside.ph')} value={q()} aria-label={t('aside.btn')}
                 onInput={(e) => setQ(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && ask()} />
          <button class="btn btn-glass" disabled={busy() || !q().trim()} onClick={ask}>{busy() ? '…' : t('aside.send')}</button>
          <Show when={a()}><div class="aside-ans" role="status">{a()}</div></Show>
        </div>
      </Show>
    </div>
  )
}
