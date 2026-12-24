import { ask } from '../services/dialog.js'
import { requestedSchedule, requestSchedule } from '../stores/scheduleNav.js'
/**
 * SchedulesPanel.jsx — Tareas programadas (1.3): prompts que se ejecutan solos mientras la app está abierta.
 * Datos: /api/schedules. Cada ejecución es una llamada al modelo local por defecto sin herramientas, memoria ni red; con herramientas, escribir exige una concesión con caducidad.
 */
import { createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { pollWhileVisible } from '../services/poll.js'
import { errorMessage } from '../services/errors.js'
import { setPendingPrompt } from '../stores/chat.js'
import { Toggle } from './SettingControls.jsx'
import { SCHEDULE_TEMPLATES, applyTemplate } from '../widgets/scheduleTemplates.js'
import DailyReportCard from './DailyReportCard.jsx'

const EVERY = [[15, '15 min'], [30, '30 min'], [60, '1 h'], [120, '2 h'], [360, '6 h'], [720, '12 h'], [1440, '24 h']]
const dayName = (i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' })   // 2024-01-01 fue lunes
const fmt = (iso) => { try { return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) } catch { return '' } }

export function describe(task) {
  if (task.kind === 'monthly') return t('sch.kind_monthly') + ' · ' + task.days[0] + ' · ' + task.at + ' ' + (task.tz || '')
  if (task.kind === 'daily') return t('sch.daily_at').replace('{t}', task.at)
  if (task.kind === 'weekly') return t('sch.weekly_at').replace('{d}', task.days.map(dayName).join(' ')).replace('{t}', task.at)
  if (task.kind === 'interval') return t('sch.every_n').replace('{n}', (EVERY.find(e => e[0] === task.every_min) || [0, task.every_min + ' min'])[1])
  return t('sch.once_at').replace('{t}', fmt(task.at))
}

export default function SchedulesPanel() {
  const [tasks, setTasks] = createSignal([])
  const [running, setRunning] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [open, setOpen] = createSignal('')
  const [form, setForm] = createSignal(false)
  const [f, setF] = createSignal({ title: '', prompt: '', kind: 'daily', at: '08:00', days: [0, 1, 2, 3, 4], every_min: 60, when: '', wfrom: '', wto: '', tools: 'none' })
  const set = (k, v) => setF({ ...f(), [k]: v })

  async function load() {
    try { const r = await axios.get('/api/schedules'); setTasks(r.data.tasks); setRunning(r.data.running) } catch (e) { setErr(errorMessage(e)) }
  }
  onMount(() => { load(); onCleanup(pollWhileVisible(load, 8000)) })

  async function create() {
    setErr('')
    const v = f()
    const body = { title: v.title, prompt: v.prompt, kind: v.kind }
    if (v.kind === 'daily' || v.kind === 'weekly') body.at = v.at
    if (v.kind === 'weekly') body.days = v.days
    if (v.kind === 'interval') body.every_min = Number(v.every_min)
    if (v.kind === 'once') body.at = v.when
    body.tools = v.tools
    if (v.wfrom || v.wto) { body.window_from = v.wfrom; body.window_to = v.wto }
    try { await axios.post('/api/schedules', body); setForm(false); setF({ ...v, title: '', prompt: '' }); load() } catch (e) { setErr(errorMessage(e)) }
  }
  const patch = async (id, data) => { try { await axios.patch(`/api/schedules/${id}`, data); load() } catch (e) { setErr(errorMessage(e)) } }
  const grant = async (id, minutes) => { try { await axios.post(`/api/schedules/${id}/grant`, { minutes }); load() } catch (e) { setErr(errorMessage(e)) } }
  const revoke = async (id) => {
    if (!await ask(t('sch.delete') + ' · ' + id + '?')) return
    try { await axios.delete(`/api/schedules/${id}/grant`); load() } catch (e) { setErr(errorMessage(e)) } }
  const grantOn = (task) => !!task.grant_until && new Date(task.grant_until) > new Date()
  const remove = async (id) => {
    if (!await ask(t('sch.delete') + ' · ' + id + '?')) return
    try { await axios.delete(`/api/schedules/${id}`); load() } catch (e) { setErr(errorMessage(e)) } }
  async function runNow(id) {
    setErr(''); setRunning(id)
    try { await axios.post(`/api/schedules/${id}/run`, {}, { timeout: 620000 }); setOpen(id) } catch (e) { setErr(errorMessage(e)) }
    load()
  }
  const toChat = (task) => {
    setPendingPrompt(`${t('sch.context').replace('{title}', task.title)}\n\n${task.last_output}\n\n`)
    window.dispatchEvent(new CustomEvent('andromeda:go-chat'))
  }
  const toggleDay = (d) => { const cur = f().days; set('days', cur.includes(d) ? cur.filter(x => x !== d) : [...cur, d].sort()) }

  return (
    <div class="panel-page" style="max-width:820px">
      <h3 class="section-title">{t('sch.title')}</h3>
      <p class="section-sub">{t('sch.sub')}</p>
      <div class="sch-note">{t('sch.note')}</div>
      <Show when={err()}><div class="sch-err" role="alert">{err()}</div></Show>

      <div class="sch-list">
        <Show when={!tasks().length && !form()}><div class="sch-empty">{t('sch.none')}</div></Show>
        <For each={tasks()}>
          {(task) => (
            <div class="sch-card" tabindex="-1" ref={el => {
              if (requestedSchedule() === task.id) {
                requestSchedule(null)
                setOpen(task.id)
                requestAnimationFrame(() => el.focus())
              }
            }} classList={{ off: !task.enabled }}>
              <div class="sch-head">
                <div class="sch-main">
                  <div class="sch-name">{task.title}</div>
                  <Show when={task.project_id}><small>#{task.project_id}{task.require_team?' · '+t('pj17.team'):''}</small></Show>
                  <div class="sch-meta">{describe(task)}
                    <Show when={task.window_from && task.window_to}> · {task.window_from}–{task.window_to}</Show>
                    <Show when={task.enabled && task.next_run}> · {t('sch.next')} {fmt(task.next_run)}</Show>
                    <Show when={task.last_status === 'retrying'}> · <span class="sch-st st-retrying">{t('sch.st_retrying')}</span></Show>
                  </div>
                </div>
                <Toggle checked={task.enabled} label={t('sch.enabled')} onChange={(v) => patch(task.id, { enabled: v })} />
              </div>
              <Show when={task.last_run}>
                <div class="sch-last">
                  <span class={`sch-st st-${task.last_status}`}>{t('sch.st_' + task.last_status)}</span> {fmt(task.last_run)}
                  <Show when={task.last_output}>
                    <button class="mx-link" onClick={() => setOpen(open() === task.id ? '' : task.id)}>{t('sch.result')}</button>
                  </Show>
                </div>
              </Show>
              <Show when={open() === task.id && task.last_output}>
                <pre class="sch-out">{task.last_output}</pre>
                <button class="sch-btn" onClick={() => toChat(task)}>{t('sch.continue')}</button>
              </Show>
              <Show when={task.tools && task.tools !== 'none'}>
                <div class="sch-grant" classList={{ on: task.tools === 'act' && grantOn(task) }}>
                  <span>{t('sch.tools_' + task.tools)}</span>
                  <Show when={task.tools === 'act'}>
                    <span class="sch-grant-st">
                      {grantOn(task) ? t('sch.grant_until').replace('{t}', fmt(task.grant_until)) : (task.grant_until ? t('sch.grant_expired') : t('sch.grant_none'))}
                    </span>
                    <Show when={grantOn(task)}><button class="sch-btn" onClick={() => revoke(task.id)}>{t('sch.revoke')}</button></Show>
                    <Show when={!grantOn(task)}>
                      <For each={[[60, '1h'], [480, '8h'], [1440, '24h']]}>
                        {([m, k]) => <button class="sch-btn" onClick={() => grant(task.id, m)} title={t('sch.grant')}>{t('sch.grant')} · {t('sch.grant_' + k)}</button>}
                      </For>
                    </Show>
                  </Show>
                </div>
              </Show>
              <div class="sch-actions">
                <button class="sch-btn" disabled={!!running()} onClick={() => runNow(task.id)}>{running() === task.id ? t('sch.running') : t('sch.run')}</button>
                <button class="sch-btn danger" onClick={() => remove(task.id)}>{t('sch.delete')}</button>
              </div>
            </div>
          )}
        </For>
      </div>

      <Show when={!form()}><button class="sch-btn primary" onClick={() => setForm(true)}>{t('sch.new')}</button></Show>
      <Show when={form()}>
        <div class="sch-form" role="group" aria-label={t('sch.new')}>
          <div class="sch-tpls" role="group" aria-label={t('sch.tpl')}>
            <span>{t('sch.tpl')}</span>
            <For each={SCHEDULE_TEMPLATES}>{(x) => <button class="sch-btn" onClick={() => setF(applyTemplate(x.id, f(), t))}>{t(`sch.tpl.${x.id}.name`)}</button>}</For>
          </div>
          <label>{t('sch.name')}<input type="text" maxLength="80" value={f().title} onInput={e => set('title', e.currentTarget.value)} /></label>
          <label>{t('sch.prompt')}<textarea rows="4" maxLength="4000" value={f().prompt} onInput={e => set('prompt', e.currentTarget.value)} /></label>
          <div class="seg" role="group" aria-label={t('sch.kind')}>
            <For each={['daily', 'weekly', 'interval', 'once']}>
              {(k) => <button class="seg-b" classList={{ on: f().kind === k }} aria-pressed={f().kind === k} onClick={() => set('kind', k)}>{t('sch.kind_' + k)}</button>}
            </For>
          </div>
          <Show when={f().kind === 'daily' || f().kind === 'weekly'}>
            <label>{t('sch.at')}<input type="time" value={f().at} onInput={e => set('at', e.currentTarget.value)} /></label>
          </Show>
          <Show when={f().kind === 'weekly'}>
            <div class="sch-days" role="group" aria-label={t('sch.days')}>
              <For each={[0, 1, 2, 3, 4, 5, 6]}>
                {(d) => <button class="sch-day" classList={{ on: f().days.includes(d) }} aria-pressed={f().days.includes(d)} onClick={() => toggleDay(d)}>{dayName(d)}</button>}
              </For>
            </div>
          </Show>
          <Show when={f().kind === 'interval'}>
            <label>{t('sch.every')}
              <select value={String(f().every_min)} onChange={e => set('every_min', e.currentTarget.value)}>
                <For each={EVERY}>{([m, l]) => <option value={String(m)}>{l}</option>}</For>
              </select>
            </label>
          </Show>
          <Show when={f().kind === 'once'}>
            <label>{t('sch.when')}<input type="datetime-local" value={f().when} onInput={e => set('when', e.currentTarget.value)} /></label>
          </Show>
          <label>{t('sch.tools')}
            <select value={f().tools} onChange={e => set('tools', e.currentTarget.value)}>
              <For each={['none', 'read', 'act']}>{(k) => <option value={k}>{t('sch.tools_' + k)}</option>}</For>
            </select>
          </label>
          <Show when={f().tools !== 'none'}><div class="sch-hint">{t('sch.tools_hint')}</div></Show>
          <div class="sch-window" role="group" aria-label={t('sch.window')}>
            <span>{t('sch.window')}</span>
            <input type="time" aria-label={t('sch.window')} value={f().wfrom} onInput={e => set('wfrom', e.currentTarget.value)} />
            <span>{t('sch.window_to')}</span>
            <input type="time" aria-label={t('sch.window_to')} value={f().wto} onInput={e => set('wto', e.currentTarget.value)} />
          </div>
          <div class="sch-actions">
            <button class="sch-btn primary" onClick={create}>{t('sch.create')}</button>
            <button class="sch-btn" onClick={() => setForm(false)}>{t('sch.cancel')}</button>
          </div>
        </div>
      </Show>
      <DailyReportCard />
    </div>
  )
}
