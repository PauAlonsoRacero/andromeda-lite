import { toast } from './Toaster.jsx'
/**
 * CompactionNote.jsx — Aviso de que el contexto se resumió: se puede ver, editar o deshacer el resumen.
 * Deshacer no toca la conversación: solo descarta el resumen guardado (se vuelve a calcular si hace falta).
 */
import { Show, createSignal } from 'solid-js'
import axios from 'axios'
import { chatState } from '../stores/chat.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function CompactionNote(props) {
  const [open, setOpen] = createSignal(false)
  const [text, setText] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const conv = () => chatState.conversationId || 'agent'
  async function show() {
    setMsg('')
    try {
      const r = (await axios.get(`/api/agent/summary/${encodeURIComponent(conv())}`)).data
      setText(r.summary || ''); setOpen(true)
      if (!r.exists) setMsg(t('cmp.none'))
    } catch (e) { setMsg(errorMessage(e)) }
  }
  async function save() {
    try { await axios.put(`/api/agent/summary/${encodeURIComponent(conv())}`, { summary: text() }); setMsg(''); toast.success(t('cmp.saved')) } catch (e) { setMsg(errorMessage(e)) }
  }
  async function undo() {
    try { await axios.delete(`/api/agent/summary/${encodeURIComponent(conv())}`); setOpen(false); setMsg(''); toast.success(t('cmp.undone')) } catch (e) { setMsg(errorMessage(e)) }
  }
  return (
    <Show when={props.info}>
      <div class="sheet-note cmp-note" role="status">
        <div>{props.info.limit ? '⚠ ' + t('cmp.limit') : '↯ ' + t('cmp.done').replace('{n}', String(props.info.n))}
          <Show when={props.info.facts}> · {t('cmp.facts')}</Show></div>
        <div class="sch-tpls">
          <button class="sch-btn" onClick={show}>{t('cmp.view')}</button>
          <button class="sch-btn" onClick={undo}>{t('cmp.undo')}</button>
        </div>
        <Show when={open()}>
          <textarea rows="6" maxLength="4000" value={text()} onInput={e => setText(e.currentTarget.value)} aria-label={t('cmp.view')} />
          <div class="sch-tpls"><button class="sch-btn primary" onClick={save}>{t('cmp.save')}</button></div>
        </Show>
        <Show when={msg()}><div>{msg()}</div></Show>
      </div>
    </Show>
  )
}
