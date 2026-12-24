import { toast } from './Toaster.jsx'
/**
 * DailyReportCard.jsx — NEW-44: informe diario local (Ajustes → Tareas programadas). Fuentes autorizadas una por línea
 * («rss https://…» o «folder /ruta»); las RSS solo salen a la red con el consentimiento marcado. En modo propuesta el informe
 * espera a que lo publiques como documento.
 */
import { createSignal, For, Show, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { parseSources, formatSources } from '../services/dailyReport.js'

export default function DailyReportCard() {
  const [cfg, setCfg] = createSignal(null)
  const [src, setSrc] = createSignal('')
  const [reps, setReps] = createSignal([])
  const [last, setLast] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  async function load() {
    try {
      const d = (await axios.get('/api/schedules/daily-report')).data
      setCfg(d.config); setSrc(formatSources(d.config.sources)); setReps(d.reports || [])
    } catch (e) { setMsg(errorMessage(e)) }
  }
  onMount(load)
  const upd = (k, v) => setCfg({ ...cfg(), [k]: v })
  async function save() {
    try { await axios.put('/api/schedules/daily-report', { ...cfg(), sources: parseSources(src()) }); setMsg(''); toast.success(t('dr.saved')); load() } catch (e) { setMsg(errorMessage(e)) }
  }
  async function run() {
    setMsg('')
    try { setLast((await axios.post('/api/schedules/daily-report/run')).data); load() } catch (e) { setMsg(errorMessage(e)) }
  }
  async function publish(date) {
    try { await axios.post(`/api/schedules/daily-report/${date}/publish`); setMsg(''); toast.success(t('dr.published')); load() } catch (e) { setMsg(errorMessage(e)) }
  }
  return (
    <div class="sheet-card" data-testid="daily-report">
      <h4 class="section-title">{t('dr.title')}</h4>
      <p class="section-sub">{t('dr.sub')}</p>
      <Show when={cfg()}>
        <label><input type="checkbox" checked={cfg().enabled} onChange={(e) => upd('enabled', e.currentTarget.checked)} /> {t('dr.enabled')}</label>
        <label> {t('dr.at')} <input type="time" value={cfg().at} onInput={(e) => upd('at', e.currentTarget.value)} /></label>
        <label><input type="checkbox" checked={cfg().mode === 'proposal'} onChange={(e) => upd('mode', e.currentTarget.checked ? 'proposal' : 'artifact')} /> {t('dr.proposal')}</label>
        <label><input type="checkbox" checked={cfg().network_consent} onChange={(e) => upd('network_consent', e.currentTarget.checked)} /> {t('dr.consent')}</label>
        <textarea rows="4" value={src()} onInput={(e) => setSrc(e.currentTarget.value)} aria-label={t('dr.sources')} placeholder={t('dr.sources')} />
        <div class="code-add">
          <button class="btn btn-glass" onClick={save}>{t('dr.save')}</button>
          <button class="btn btn-glass" onClick={run}>{t('dr.run')}</button>
        </div>
      </Show>
      <Show when={last()}><pre class="code-diff">{last().markdown}</pre></Show>
      <For each={reps()}>{(r) => (
        <div class="code-gitfile"><code>{r.date}</code> {r.items} · {t('dr.st_' + r.status)}
          <Show when={r.down.length}> · {t('dr.down')}: {r.down.join(', ')}</Show>
          <Show when={r.status === 'proposed'}> <button class="code-undo" onClick={() => publish(r.date)}>{t('dr.publish')}</button></Show>
        </div>
      )}</For>
      <Show when={msg()}><div class="sheet-note" role="status">{msg()}</div></Show>
    </div>
  )
}
