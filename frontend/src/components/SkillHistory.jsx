import { toast } from './Toaster.jsx'
/** SkillHistory.jsx — Versiones anteriores de una skill propia: ver y restaurar (la actual se guarda antes). */
import { For, Show, createSignal } from 'solid-js'
import axios from 'axios'
import { versionLabel } from '../widgets/skillHistory.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function SkillHistory(props) {
  const [items, setItems] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const url = () => `/api/skills/user/${encodeURIComponent(props.id)}`
  async function load() {
    setMsg('')
    try { setItems((await axios.get(`${url()}/history`)).data.versions || []) } catch (e) { setMsg(errorMessage(e)) }
  }
  async function restore(v) {
    try {
      await axios.post(`${url()}/restore`, { version: v })
      setMsg(''); toast.success(t('skh.restored'))
      await load()
      props.onRestored?.()
    } catch (e) { setMsg(errorMessage(e)) }
  }
  return (
    <div class="skh">
      <Show when={items() === null}><button class="sch-btn" onClick={load}>{t('skh.show')}</button></Show>
      <Show when={items() !== null}>
        <Show when={items().length} fallback={<div class="hw-s">{t('skh.none')}</div>}>
          <For each={items()}>{(v) => (
            <div class="skh-row">
              <div><b>{versionLabel(v.version)}</b><div class="hw-s">{v.preview}</div></div>
              <button class="sch-btn" onClick={() => restore(v.version)}>{t('skh.restore')}</button>
            </div>
          )}</For>
        </Show>
      </Show>
      <Show when={msg()}><div class="hw-s">{msg()}</div></Show>
    </div>
  )
}
