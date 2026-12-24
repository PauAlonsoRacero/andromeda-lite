/** PmnHub.jsx — PMN-025/027/031/032: un solo diálogo con cuatro pestañas: primeros pasos por objetivo (con demo sintética de memoria),
 * compatibilidad del escritorio, apariencia/accesibilidad y trabajo en segundo plano (energía). Solo LEE y muestra; elegir un objetivo no
 * escribe ajustes ni concede archivos, red o arranque. Lo no verificado en macOS/Windows reales se dice como tal. */
import { createSignal, createResource, For, Show, onMount } from 'solid-js'
import { tp as t } from '../services/pmnText.js'
import { syspref, setSyspref } from '../stores/syspref.js'
import { readSystemPrefs, TEXT_SCALES } from '../services/display.js'
import { collect, reportText } from '../services/compat.js'
import { demoRun, stateRank } from '../services/guide.js'
import { format } from '../services/announce.js'

const TABS = ['start', 'compat', 'look', 'power']
const getJson = (url) => fetch(url).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))

function Start(props) {
  const [info] = createResource(() => getJson('/api/diagnostics/onboarding'))
  const [goal, setGoal] = createSignal('isolated')
  const [step, setStep] = createSignal(0)
  const demo = () => demoRun(info()?.demo || [], step())
  const label = (s) => t(`pmn.demo_s_${s.op}${s.op === 'ask' ? '_' + s.mode : ''}`)
  const answer = (o) => (o.kind === 'none' ? t('pmn.demo_a_none') : format(t(o.from === 'previous' ? 'pmn.demo_a_previous' : 'pmn.demo_a_current'), { fact: t(`pmn.demo_fact_${o.fact}`) }))
  return (
    <Show when={info()} fallback={<p class="sheet-sub" role="status">{t('pmn.cp_loading')}</p>}>
      <p class="sheet-sub">{t('pmn.ob_intro')}</p>
      <div class="pmn-goals" role="group" aria-label={t('pmn.hub_tab_start')}>
        <For each={info().presets}>{(p) => (
          <button class="btn btn-glass" aria-pressed={goal() === p.id} onClick={() => setGoal(p.id)}>{t(`pmn.ob_goal_${p.id}`)}</button>
        )}</For>
      </div>
      <p class="pmn-desc" data-testid="pmn-goal-desc">{t(`pmn.ob_goal_${goal()}_d`)}</p>
      <ul class="pmn-list"><For each={info().orientation}>{(o) => <li>{t(`pmn.ob_o_${o}`)}</li>}</For></ul>
      <p class="sheet-sub">{t('pmn.ob_no_grant')}</p>
      <button class="btn btn-glass" onClick={() => props.openSettings?.(info().presets.find((p) => p.id === goal())?.section)}>{t('pmn.ob_change')}</button>
      <h3 class="pmn-h">{t('pmn.ob_features')}</h3>
      <p class="sheet-sub">{t('pmn.ob_real_os')}</p>
      <table class="pmn-table"><tbody>
        <For each={info().features}>{(f) => (
          <tr><th scope="row">{t(`pmn.ft_${f.id}`)}</th><td data-state={f.state}>{t(`pmn.st_${f.state}`)} <span class="pmn-rank" aria-hidden="true">{stateRank(f.state) + 1}/4</span></td></tr>
        )}</For>
      </tbody></table>
      <h3 class="pmn-h">{t('pmn.demo_title')}</h3>
      <p class="sheet-sub">{t('pmn.demo_note')}</p>
      <ol class="pmn-list" data-testid="pmn-demo">
        <For each={demo().frames}>{(fr) => (
          <li>{label(fr.step)}{fr.step.fact ? `: ${t('pmn.demo_fact_' + fr.step.fact)}` : ''}{fr.out ? ` → ${answer(fr.out)}` : ''}</li>
        )}</For>
      </ol>
      <div class="sheet-actions">
        <button class="btn btn-glass" disabled={step() === 0} onClick={() => setStep(0)}>{t('pmn.demo_reset')}</button>
        <button class="btn btn-primary" disabled={step() >= (info().demo || []).length} onClick={() => setStep((n) => n + 1)}>{t('pmn.demo_next')}</button>
      </div>
    </Show>
  )
}

function Compat() {
  const [data, { refetch }] = createResource(async () => ({ server: await getJson('/api/diagnostics/compat'), client: await collect(window) }))
  const [copied, setCopied] = createSignal(false)
  const copy = async () => { try { await navigator.clipboard.writeText(reportText(data().server, data().client)); setCopied(true); setTimeout(() => setCopied(false), 2000) } catch { /* sin permiso: se puede seleccionar el texto */ } }
  const rows = () => [...(data()?.server?.features || []), ...(data()?.client?.features || [])]
  return (
    <Show when={!data.error} fallback={<p class="sheet-sub" role="alert">{t('pmn.cp_error')}</p>}>
      <Show when={data()} fallback={<p class="sheet-sub" role="status">{t('pmn.cp_loading')}</p>}>
        <p class="sheet-sub">{t('pmn.cp_intro')}</p>
        <table class="pmn-table"><tbody>
          <tr><th scope="row">{t('pmn.cp_app')}</th><td>{data().server.app.version || '—'}</td></tr>
          <tr><th scope="row">{t('pmn.cp_runtime')}</th><td>{data().server.runtime.os} {data().server.runtime.os_release} · Python {data().server.runtime.python}</td></tr>
          <tr><th scope="row">{t('pmn.cp_renderer')}</th><td>{data().client.renderer.engine} {data().client.renderer.version || ''} <em>({data().server.renderer.engine})</em></td></tr>
          <tr><th scope="row">{t('pmn.cp_layout')}</th><td>{data().client.layout.supported ? data().client.layout.family : t('pmn.cp_unsupported')} {data().client.layout.language}</td></tr>
        </tbody></table>
        <h3 class="pmn-h">{t('pmn.cp_features')}</h3>
        <table class="pmn-table" data-testid="pmn-features"><tbody>
          <For each={rows()}>{(f) => <tr><th scope="row">{f.id}</th><td data-status={f.status}>{t(`pmn.cp_${f.status}`)}{f.detail ? ` · ${f.detail}` : ''}</td></tr>}</For>
        </tbody></table>
        <p class="sheet-sub">{t('pmn.cp_unverified')}</p>
        <div class="sheet-actions">
          <button class="btn btn-glass" onClick={() => refetch()}>{t('pmn.cp_refresh')}</button>
          <button class="btn btn-primary" onClick={copy}>{copied() ? t('pmn.cp_copied') : t('pmn.cp_copy')}</button>
        </div>
      </Show>
    </Show>
  )
}

function Look() {
  const sys = () => readSystemPrefs(window)
  const Seg = (p) => (
    <div class="pmn-row" role="group" aria-label={p.label}>
      <span class="pmn-lbl">{p.label}</span>
      <For each={p.options}>{(o) => <button class="btn btn-glass" aria-label={`${p.label}: ${o[1]}`} aria-pressed={syspref()[p.field] === o[0]} onClick={() => setSyspref({ [p.field]: o[0] })}>{o[1]}</button>}</For>
    </div>
  )
  const tri = [['system', t('pmn.ap_system')], ['on', t('pmn.ap_on')], ['off', t('pmn.ap_off')]]
  return (
    <>
      <Seg field="theme" label={t('pmn.ap_theme')} options={[['system', t('pmn.ap_system')], ['light', t('pmn.ap_light')], ['dark', t('pmn.ap_dark')]]} />
      <Seg field="reduceMotion" label={t('pmn.ap_motion')} options={tri} />
      <Seg field="contrast" label={t('pmn.ap_contrast')} options={tri} />
      <Seg field="transparency" label={t('pmn.ap_transparency')} options={tri} />
      <Seg field="textScale" label={t('pmn.ap_text')} options={TEXT_SCALES.map((v) => [v, `${Math.round(v * 100)}%`])} />
      <p class="sheet-sub">{format(t('pmn.ap_sys_now'), { state: Object.entries(sys()).filter(([, v]) => v).map(([k]) => k).join(', ') || '—' })}</p>
      <Show when={sys().forcedColors}><p class="sheet-sub">{t('pmn.ap_forced')}</p></Show>
    </>
  )
}

function Power() {
  const [p, { refetch }] = createResource(() => getJson('/api/diagnostics/power'))
  const msg = (s) => s.paused_reason === 'bateria' ? t('pmn.pw_state_battery') : s.paused_reason === 'suspendido' ? t('pmn.pw_state_suspended')
    : s.paused_reason === 'reanudando' ? format(t('pmn.pw_state_settling'), { s: Math.ceil(s.settling_s) }) : s.source === 'unknown' ? t('pmn.pw_state_unknown') : t('pmn.pw_state_ok')
  return (
    <Show when={p()} fallback={<p class="sheet-sub" role="status">{t('pmn.cp_loading')}</p>}>
      <p class="sheet-sub">{t('pmn.pw_intro')}</p>
      <p class="pmn-desc" role="status" data-testid="pmn-power-state">{msg(p())}</p>
      <button class="btn btn-glass" onClick={() => refetch()}>{t('pmn.cp_refresh')}</button>
    </Show>
  )
}

export default function PmnHub(props) {
  const [tab, setTab] = createSignal('start')
  let tabsEl
  const onKey = (e) => {
    const i = TABS.indexOf(tab())
    const n = e.key === 'ArrowRight' ? (i + 1) % TABS.length : e.key === 'ArrowLeft' ? (i + TABS.length - 1) % TABS.length : e.key === 'Home' ? 0 : e.key === 'End' ? TABS.length - 1 : -1
    if (n < 0) return
    e.preventDefault(); setTab(TABS[n]); tabsEl?.querySelector(`[data-tab="${TABS[n]}"]`)?.focus()
  }
  onMount(() => tabsEl?.querySelector('[aria-selected="true"]')?.focus())
  return (
    <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) props.onClose?.() }}>
      <div class="sheet pmn-hub" role="dialog" aria-modal="true" aria-label={t('pmn.hub_title')} data-testid="pmn-hub">
        <h2 class="sheet-title">{t('pmn.hub_title')}</h2>
        <div class="pmn-tabs" role="tablist" aria-label={t('pmn.hub_title')} ref={tabsEl} onKeyDown={onKey}>
          <For each={TABS}>{(id) => (
            <button role="tab" id={`pmn-tab-${id}`} data-tab={id} aria-selected={tab() === id} aria-controls={`pmn-panel-${id}`} tabindex={tab() === id ? 0 : -1}
              class="btn btn-glass" onClick={() => setTab(id)}>{t(`pmn.hub_tab_${id}`)}</button>
          )}</For>
        </div>
        <div role="tabpanel" id={`pmn-panel-${tab()}`} aria-labelledby={`pmn-tab-${tab()}`} tabindex="0">
          <Show when={tab() === 'start'}><Start openSettings={props.openSettings} /></Show>
          <Show when={tab() === 'compat'}><Compat /></Show>
          <Show when={tab() === 'look'}><Look /></Show>
          <Show when={tab() === 'power'}><Power /></Show>
        </div>
        <div class="sheet-actions"><button class="btn btn-glass" onClick={() => props.onClose?.()}>{t('pmn.cp_close')}</button></div>
      </div>
    </div>
  )
}
