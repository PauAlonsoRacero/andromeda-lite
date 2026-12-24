/**
 * RoomsPanel.jsx — NEW-39: salas de agentes temporales (GET/POST /api/rooms…). Se monta dentro de la pestaña «Tareas» de Code.
 * Crear desde plantilla con un objetivo, ver estado/uso/resultados, cancelar (cancela sus tareas) y decidir en revisión: el acuerdo
 * entre agentes no cierra la sala; solo «Aprobar» o «Rechazar» de una persona.
 */
import { For, Show, createSignal, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { forcedModel } from '../stores/activeModel.js'

const ACTIVE = ['open', 'working']

export default function RoomsPanel(props) {
  const [rooms, setRooms] = createSignal([])
  const [tpls, setTpls] = createSignal({})
  const [tpl, setTpl] = createSignal('research')
  const [goal, setGoal] = createSignal('')
  const [open, setOpen] = createSignal(null)
  const [err, setErr] = createSignal('')
  let timer
  const fail = (e) => setErr(t(e?.response?.data?.error_key || 'room.failed'))
  async function load() {
    clearTimeout(timer)
    try {
      const list = (await axios.get('/api/rooms')).data.rooms || []
      setRooms(list)
      if (open()) setOpen((await axios.get(`/api/rooms/${open().id}`)).data.room)
      if (list.some(r => ACTIVE.includes(r.status))) timer = setTimeout(load, 2000)
    } catch (e) { fail(e) }
  }
  async function create() {
    setErr('')
    try {
      const r = (await axios.post('/api/rooms', { template: tpl(), goal: goal(), model: props.model || forcedModel() || '' })).data.room
      setGoal(''); setOpen(r); load()
    } catch (e) { fail(e) }
  }
  async function act(path, body) {
    try { setOpen((await axios.post(`/api/rooms/${open().id}/${path}`, body)).data.room); load() } catch (e) { fail(e) }
  }
  async function show(id) {
    try { setOpen((await axios.get(`/api/rooms/${id}`)).data.room) } catch (e) { fail(e) }
  }
  onMount(async () => {
    try { setTpls((await axios.get('/api/rooms/templates')).data.templates || {}) } catch { /* sin servidor */ }
    load()
  })
  onCleanup(() => clearTimeout(timer))
  return (
    <div class="code-tasks" data-testid="rooms-panel">
      <div class="code-cap">{t('room.title')}</div>
      <div class="tk-row">
        <select aria-label={t('room.template')} value={tpl()} onChange={e => setTpl(e.currentTarget.value)}>
          <For each={Object.keys(tpls())}>{(k) => <option value={k}>{k}</option>}</For>
        </select>
        <input class="tk-title" aria-label={t('room.goal')} placeholder={t('room.goal')} value={goal()} onInput={e => setGoal(e.currentTarget.value)} />
        <button class="code-undo" disabled={!goal().trim()} onClick={create}>{t('room.create')}</button>
      </div>
      <Show when={err()}><div class="code-note" role="alert">{err()}</div></Show>
      <ul class="tk-list">
        <For each={rooms()}>{(r) => (
          <li class="tk-item" data-status={r.status}>
            <div class="tk-row">
              <span class="tk-st">{t('room.st_' + r.status)}</span>
              <button class="tk-title code-undo" title={r.goal} onClick={() => show(r.id)}>{r.goal}</button>
            </div>
          </li>
        )}</For>
      </ul>
      <Show when={open()}>
        <div class="tk-item" data-testid="room-detail">
          <div class="tk-row tk-meta">
            <span>{t('room.st_' + open().status)}</span>
            <span>{t('tasks.tokens')} {open().usage?.tokens ?? 0}</span>
            <span>{t('room.calls')} {open().usage?.calls ?? 0}/{open().budget?.max_calls}</span>
          </div>
          <For each={Object.entries(open().results || {})}>{([name, res]) => (
            <div class="tk-row tk-meta"><strong>{name}</strong> <span class="tk-title" title={res.summary}>{res.summary}</span></div>
          )}</For>
          <Show when={open().status === 'review'}>
            <div class="tk-note">{t('room.review_note')}</div>
            <button class="code-undo" onClick={() => act('review', { approved: true })}>{t('room.approve')}</button>
            <button class="code-undo" onClick={() => act('review', { approved: false })}>{t('room.reject')}</button>
          </Show>
          <Show when={[...ACTIVE, 'review'].includes(open().status)}>
            <button class="code-undo" onClick={() => act('cancel', {})}>{t('room.cancel')}</button>
          </Show>
        </div>
      </Show>
    </div>
  )
}
