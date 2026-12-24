/**
 * SetupWizard.jsx — NEW-50: asistente único de instalación (Modelos). Detecta, recomienda con coste en disco/RAM, enseña la ORDEN
 * EXACTA de cada paso y solo ejecuta lo que apruebas (por huella). Cancelar a mitad deja lo terminado registrado; desinstalar deshace.
 */
import { createSignal, For, Show, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function SetupWizard() {
  const [det, setDet] = createSignal(null)
  const [pick, setPick] = createSignal([])
  const [wiz, setWiz] = createSignal(null)
  const [ok, setOk] = createSignal([])
  const [msg, setMsg] = createSignal('')
  async function load() { try { setDet((await axios.get('/api/models/setup')).data) } catch (e) { setMsg(errorMessage(e)) } }
  onMount(load)
  const toggle = (sig, set, v) => set(sig().includes(v) ? sig().filter(x => x !== v) : [...sig(), v])
  async function planIt() {
    const steps = det().suggestions.filter(s => pick().includes(s.target)).map(s => ({ kind: s.kind, target: s.target, cost: s.cost }))
    try { setWiz((await axios.post('/api/models/setup/plan', { steps })).data); setOk([]) } catch (e) { setMsg(errorMessage(e)) }
  }
  async function run() {
    try { setWiz((await axios.post(`/api/models/setup/${wiz().id}/run`, { approved: ok() })).data) } catch (e) { setMsg(errorMessage(e)) }
    load()
  }
  async function cancel() { try { await axios.post(`/api/models/setup/${wiz().id}/cancel`) } catch { /* ya terminó */ } }
  async function uninstall(p) {
    try { await axios.post('/api/models/setup/uninstall', { approved: [p.fingerprint] }) } catch (e) { setMsg(errorMessage(e)) }
    load()
  }
  return (
    <section class="sheet-card" data-testid="setup-wizard">
      <h4 class="section-title">{t('sw.title')}</h4>
      <p class="section-sub">{t('sw.sub')}</p>
      <Show when={det()}>
        <div class="code-gitfile">Ollama: {det().ollama} · {t('sw.installed')}: {det().installed_models.length}</div>
        <For each={det().suggestions.filter(s => !s.installed).slice(0, 6)}>{(s) => (
          <label class="code-gitfile"><input type="checkbox" checked={pick().includes(s.target)} onChange={() => toggle(pick, setPick, s.target)} />
            {' '}<code>{s.target}</code> · {s.cost.disk_gb ?? '?'} GB {t('sw.disk')} · {s.cost.ram_gb ?? '?'} GB RAM ({t('sw.estimated')})</label>
        )}</For>
        <button class="btn btn-glass" disabled={!pick().length} onClick={planIt}>{t('sw.plan')}</button>
      </Show>
      <Show when={wiz()}>
        <For each={wiz().steps}>{(s) => (
          <label class="code-gitfile" data-testid="setup-step"><input type="checkbox" disabled={s.status !== 'pending'} checked={ok().includes(s.fingerprint)}
            onChange={() => toggle(ok, setOk, s.fingerprint)} /> <code>{s.command}</code> · {s.integrity} · {s.status}</label>
        )}</For>
        <div class="code-add">
          <button class="btn btn-glass" disabled={!ok().length} onClick={run}>{t('sw.run')}</button>
          <button class="btn btn-glass" onClick={cancel}>{t('sw.cancel')}</button>
        </div>
      </Show>
      <Show when={det()?.uninstall?.length}>
        <b>{t('sw.log')}</b>
        <For each={det().uninstall}>{(p) => (
          <div class="code-gitfile"><code>{p.command}</code> <button class="code-undo" onClick={() => uninstall(p)}>{t('sw.uninstall')}</button></div>
        )}</For>
      </Show>
      <Show when={msg()}><div class="sheet-note" role="status">{msg()}</div></Show>
    </section>
  )
}
