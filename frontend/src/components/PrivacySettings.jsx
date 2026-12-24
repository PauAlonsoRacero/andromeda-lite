import { createUniqueId } from 'solid-js'
import { ask } from '../services/dialog.js'
import '../styles/settingsFold.css'
import '../styles/privacy.css'
/**
 * PrivacySettings.jsx — «Privacidad y seguridad»: el estado REAL de cada protección (/api/security/overview), qué ha salido
 * del equipo (/api/network/log) y el informe de soporte con vista previa (/api/support/{preview,save}).
 * UI-03: una sola sección con dos vistas (control segmentado Privacidad / Seguridad); `props.view` abre una de ellas.
 */
import { createSignal, For, Show, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import SecuritySettings from './SecuritySettings.jsx'
import DoctorCard from './DoctorCard.jsx'

const J = { 'Content-Type': 'application/json' }
const hora = (ts) => { try { return new Date(ts * 1000).toLocaleTimeString() } catch { return '' } }

const GROUPS = ['network', 'local', 'secrets', 'agent', 'extend', 'memory']
// Dónde se cambia cada control (sección de Ajustes); los que no aparecen no son configurables desde la interfaz
const GO = { offline: 'capabilities', egress: 'capabilities', mem_sensitive: 'capabilities', keys: 'mcp', mcp_fingerprint: 'mcp', mcp_imported: 'mcp', skill_scanner: 'memory' }

export default function PrivacySettings(props) {
  const [net, setNet] = createSignal({ offline: false, connections: [] })
  const [sec, setSec] = createSignal(null)
  const [prev, setPrev] = createSignal(null)
  const [saved, setSaved] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const group = createUniqueId()
  const [view, setView] = createSignal(props.view === 'security' ? 'security' : 'privacy')

  async function load() {
    const get = async (u) => { try { const r = await fetch(u); return r.ok ? await r.json() : null } catch { return null } }
    const [log, ov] = await Promise.all([get('/api/network/log?limit=100'), get('/api/security/overview')])
    if (log) setNet(log)
    setSec(ov)
  }
  const fill = (txt, p) => Object.entries(p || {}).reduce((a, [k, v]) => a.replace(`{${k}}`, v), txt)
  const detail = (c) => {
    if (c.id === 'sandbox') return t('sec.sb_' + (c.params.kind || 'none'))
    if (c.id === 'keys') return t('sec.k_' + (c.params.mode || 'file'))
    return ''
  }
  const byGroup = (g) => (sec()?.controls || []).filter(c => c.group === g)
  onMount(load)

  const [failed, setFailed] = createSignal(false)
  async function clear() {
    if (!await ask(t('pv.clear'))) return
    setFailed(false)
    try {
      const r = await fetch('/api/network/log', { method: 'DELETE' })
      if (!r.ok) throw new Error()
      await load()
    } catch { setFailed(true) }
  }
  async function preview() { setFailed(false); setSaved(''); try { const r = await fetch('/api/support/preview'); if (!r.ok) throw new Error(); setPrev(await r.json()) } catch { setFailed(true); setPrev(null) } }
  async function save() {
    setBusy(true)
    setFailed(false)
    setSaved('')
    try { const r = await fetch('/api/support/save', { method: 'POST', headers: J, body: '{}' }); const j = await r.json(); if (!r.ok || !j.path) throw new Error(); setSaved(j.path) } catch { setFailed(true) }
    setBusy(false)
  }

  return (
    <div class="panel-page pv-page">
      <h3 class="section-title">{t('pv.title')}</h3>
      <div class="seg pv-views" role="tablist" aria-label={t('pv.title')}>
        <For each={['privacy', 'security']}>{(v) => (
          <button class="seg-b" role="tab" id={group + '-' + v} aria-controls={group} tabindex={view() === v ? 0 : -1} classList={{ on: view() === v }} aria-selected={view() === v} onClick={() => setView(v)}>
            {t(v === 'privacy' ? 'pv.view_privacy' : 'pv.view_security')}
          </button>
        )}</For>
      </div>
      <div id={group} role="tabpanel" aria-labelledby={group + '-' + view()} tabindex="0">
      <Show when={view() === 'security'}><SecuritySettings /></Show>
      <Show when={view() === 'privacy'}>
      <p class="section-sub">{t('sec.sub')}</p>
      <Show when={sec()}>
        <p class="sec-sum" role="status">
          <span class="sec-pill on">{fill(t('sec.sum_on'), { n: sec().summary.on })}</span>
          <Show when={sec().summary.warn}><span class="sec-pill warn">{fill(t('sec.sum_warn'), { n: sec().summary.warn })}</span></Show>
          <Show when={sec().summary.off}><span class="sec-pill off">{fill(t('sec.sum_off'), { n: sec().summary.off })}</span></Show>
        </p>
        <For each={GROUPS}>{(g) => (
          <Show when={byGroup(g).length}>
            <h4 class="section-title sec-h">{t('sec.g_' + g)}</h4>
            <div class="sheet-card">
              <For each={byGroup(g)}>{(c) => (
                <div class="sec-row" data-control={c.id} data-state={c.state}>
                  <div class="pv-col-flex">
                    <b>{t(`sec.${c.id}.t`)}</b>
                    <small>{fill(t(`sec.${c.id}.d`), c.params)}</small>
                    <Show when={detail(c)}><small class="sec-detail">{detail(c)}</small></Show>
                  </div>
                  <span class={`sec-pill ${c.state}`}>{t('sec.st_' + c.state)}</span>
                  <Show when={GO[c.id] && props.onGo}><button class="sp-undo" onClick={() => props.onGo(GO[c.id])}>{t(c.state === 'warn' ? 'sec.review' : 'sec.change')}</button></Show>
                </div>
              )}</For>
            </div>
          </Show>
        )}</For>
      </Show>

      <h4 class="section-title sec-h">{t('sec.network_title')}</h4>
      <Show when={net().connections.length} fallback={<div class="sheet-card"><p class="sp-empty">{t('pv.none')}</p></div>}>
        <div class="sheet-card"><table class="pv-table">
          <thead><tr><th>{t('pv.time')}</th><th>{t('pv.purpose')}</th><th>{t('pv.host')}</th><th>{t('pv.status')}</th></tr></thead>
          <tbody><For each={net().connections}>{(c) => (
            <tr><td>{hora(c.ts)}</td><td>{c.purpose}</td><td>{c.host}</td><td>{c.allowed ? t('pv.allowed') : t('pv.blocked')}</td></tr>
          )}</For></tbody>
        </table></div>
      </Show>
      <div class="sec-under"><p class="sheet-note">{t('pv.session_note')}</p>
        <Show when={net().connections.length}><button class="btn btn-glass sec-danger" onClick={clear}>{t('pv.clear')}</button></Show></div>

      <DoctorCard />
      <h4 class="section-title sec-h">{t('pv.support')}</h4>
      <p class="section-sub">{t('pv.support_sub')}</p>
      <Show when={!prev()}><button class="btn btn-glass" onClick={preview}>{t('pv.preview')}</button></Show>
      <Show when={prev()}>
        <For each={prev().sections}>{(s) => (
          <details class="sheet-card"><summary><b>{s.name}</b> · {s.items}</summary><div class="disclosure-grid"><div><pre class="ag-detail pv-sample">{s.sample}</pre></div></div></details>
        )}</For>
        <div class="sheet-note">{t('pv.never')}: {prev().never_included.join(', ')}.</div>
        <div class="sheet-actions">
          <button class="btn btn-glass" onClick={() => setPrev(null)}>{t('bk.back')}</button>
          <button class="btn btn-primary" disabled={busy()} onClick={save}>{t('pv.save')}</button>
        </div>
        <Show when={saved()}><p class="sp-note" role="status">{t('pv.saved')}: {saved()}</p></Show>
      </Show>
      <Show when={failed()}><p role="alert">{t('sec.load_error')}</p></Show>
      </Show>
      </div>
    </div>
  )
}
