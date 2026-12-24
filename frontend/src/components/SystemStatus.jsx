/**
 * SystemStatus.jsx — Panel de diagnóstico del sistema.
 * Modal con estado completo: hardware, Ollama, modelos cargados, VRAM, etc.
 * Se abre desde la topbar.
 */
import { Portal } from 'solid-js/web'
import { createSignal, createMemo, onMount, onCleanup, Show, For } from 'solid-js'
import axios from 'axios'
import { hardware, liveUsage, health, policy } from '../stores/hardware.js'
import { isPro } from '../stores/edition.js'
import { t } from '../stores/i18n.js'
import { extMonitorPort, setExtMonitorPort } from '../stores/settings.js'
import { openStream, pushRing, series, fmtBytes, fmtRate, niceMax, statusOf } from '../services/sysstream.js'
import LineChart from './LineChart.jsx'
import InferenceHealth from './InferenceHealth.jsx'
import AgentHealth from './AgentHealth.jsx'

function StatRow({ label, value, ok, warn }) {
  const color = ok === true ? 'var(--green)' : ok === false ? 'var(--red)' : warn ? 'var(--amber)' : 'var(--text-2)'
  return (
    <div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--hairline)">
      <span style="font-size:var(--fs-sm);color:var(--text-3)">{label}</span>
      <span style={`font-size:var(--fs-sm);font-family:var(--mono);color:${color}`}>{value}</span>
    </div>
  )
}

// props sin desestructurar: `closing` cambia con el tiempo y, leído una sola
// vez, la animación de cierre no se aplicaba nunca (el panel se cerraba de golpe).
export default function SystemStatus(props) {
  const onClose = (e) => props.onClose?.(e)
  const [vramPlan, setVramPlan] = createSignal(null)
  const [ring, setRing] = createSignal([])
  const [ollama, setOllama] = createSignal(null)
  const [conn, setConn] = createSignal('retry')
  const [info, setInfo] = createSignal(null)
  const [procs, setProcs] = createSignal(null)
  const [copied, setCopied] = createSignal(false)
  const [portDraft, setPortDraft] = createSignal(extMonitorPort() ? String(extMonitorPort()) : '')
  const [extMsg, setExtMsg] = createSignal(null)

  const last = () => ring().at(-1)
  const alerts = () => last()?.alerts || []
  const ollamaState = () => statusOf(ollama(), alerts())

  onMount(() => {
    axios.get('/api/health/vram-plan').then((r) => setVramPlan(r.data)).catch(() => {})
    axios.get('/api/system/info').then((r) => setInfo(r.data)).catch(() => {})
    let stop = null
    // Solo se mide con el panel abierto y la ventana visible: al ocultarla se cierra la conexión
    const start = () => { if (!stop) stop = openStream({ extPort: extMonitorPort() || null, onState: setConn, onSample: (e) => { setRing((r) => pushRing(r, { ...e.sample })); if (e.ollama) setOllama(e.ollama) } }) }
    const halt = () => { stop?.(); stop = null }
    const vis = () => (document.hidden ? halt() : start())
    document.addEventListener('visibilitychange', vis)
    vis()
    onCleanup(() => { halt(); document.removeEventListener('visibilitychange', vis) })
  })

  const cores = () => last()?.cpu?.per_core || []
  const gpu = () => last()?.gpus?.[0]
  const ioSeries = (a, b, na, nb) => {
    const A = series(ring(), (x) => x.io[a]), B = series(ring(), (x) => x.io[b])
    return { max: niceMax([...A, ...B]), list: [{ name: na, color: 'var(--accent)', data: A }, { name: nb, color: 'var(--green)', data: B }] }
  }
  const disk = createMemo(() => ioSeries('disk_read_bps', 'disk_write_bps', t('sm.read'), t('sm.write')))
  const net = createMemo(() => ioSeries('net_rx_bps', 'net_tx_bps', t('sm.down'), t('sm.up')))
  const hot = (c) => (c >= 95 ? 'hot' : c >= 80 ? 'warm' : '')

  async function copySupport() {
    try {
      const r = await axios.get('/api/system/support-info')
      await navigator.clipboard.writeText(r.data.text)
      setCopied(true); setTimeout(() => setCopied(false), 1800)
    } catch { /* sin portapapeles: el usuario puede seleccionar el texto de la tarjeta */ }
  }
  async function loadProcs() {
    try { setProcs((await axios.get('/api/system/processes')).data.processes) } catch { setProcs([]) }
  }
  async function testExt() {
    const port = parseInt(portDraft(), 10)
    if (!(port >= 1024 && port <= 65535)) { setExtMsg({ ok: false, text: t('sm.ext_bad') }); return }
    try {
      const r = (await axios.post('/api/system/external-test', { port })).data
      if (r.ok) { setExtMonitorPort(port); setExtMsg({ ok: true, text: t('sm.ext_ok').replace('{n}', String(r.temps.length)) }) }
      else setExtMsg({ ok: false, text: t('sm.ext_err') })
    } catch { setExtMsg({ ok: false, text: t('sm.ext_err') }) }
  }
  function forgetExt() { setExtMonitorPort(0); setPortDraft(''); setExtMsg(null) }

  const hw  = hardware
  const live = liveUsage
  const pol = policy

  return (
    <Portal>
    <div class={`sys-overlay${props.closing ? ' closing' : ''}`} onClick={onClose}>
      <div class="sys-modal sm-modal" role="dialog" aria-label={t('sys.title')} onClick={e => e.stopPropagation()}>
        <div class="settings-title">
          <span style="font-weight:700;font-size:var(--fs-md)">{t('sys.title')}</span>
          <span class="sm-conn" classList={{ live: conn() === 'live' }} role="status">{conn() === 'live' ? t('sm.live') : t('sm.retry')}</span>
          <button class="ctl-close" style="margin-left:auto" onClick={onClose} title={t('chat.close')} aria-label={t('chat.close')}>
            <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3l10 10M13 3 3 13" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
          </button>
        </div>

        <Show when={alerts().length}>
          <div class="sm-alerts" role="alert">
            <For each={alerts()}>{(a) => <div class={`sm-alert ${a.severity}`}>{a.severity === 'info' ? 'ℹ' : '⚠'} {t('sm.alert_' + a.code).replace('{v}', String(Math.round(a.value)))}</div>}</For>
          </div>
        </Show>

        <Show when={last()} fallback={<div style="text-align:center;padding:30px;color:var(--text-3)"><span class="spin" /> {t('sm.measuring')}</div>}>
          <div class="sm-grid-2">
            {/* CPU */}
            <section class="sm-card">
              <h3>{t('sm.cpu')} <small>{last().cpu.freq_mhz ? `${(last().cpu.freq_mhz / 1000).toFixed(2)} GHz` : ''}</small></h3>
              <LineChart label={t('sm.cpu')} series={[{ name: 'CPU', color: 'var(--accent)', data: series(ring(), (x) => x.cpu.total_pct) }]} />
              <div class="sm-cores" role="img" aria-label={t('sm.cores')}>
                <For each={cores()}>{(c, i) => <span class="sm-core" title={`#${i() + 1}: ${Math.round(c)} %`}><span style={{ height: `${Math.max(2, c)}%` }} classList={{ hi: c >= 90 }} /></span>}</For>
              </div>
            </section>
            {/* RAM / swap */}
            <section class="sm-card">
              <h3>{t('sm.ram')} <small>{last().mem.used_gb} / {last().mem.total_gb} GB</small></h3>
              <LineChart label={t('sm.ram')} series={[
                { name: 'RAM', color: 'var(--accent)', data: series(ring(), (x) => x.mem.used_pct) },
                ...(last().swap.total_gb > 0 ? [{ name: 'Swap', color: 'var(--amber)', data: series(ring(), (x) => x.swap.used_pct) }] : [])]} />
              <Show when={last().unified_memory}><div class="sm-note">{t('sm.unified')}</div></Show>
            </section>
            {/* GPU / VRAM */}
            <section class="sm-card">
              <h3>{t('sm.gpu')} <small>{gpu()?.name || ''}</small></h3>
              <Show when={gpu()} fallback={<div class="sm-note">{t('sm.no_gpu')}</div>}>
                <LineChart label={t('sm.gpu')} series={[
                  { name: 'GPU', color: 'var(--accent)', data: series(ring(), (x) => x.gpus?.[0]?.util_pct) },
                  { name: 'VRAM', color: 'var(--green)', data: series(ring(), (x) => x.gpus?.[0]?.vram_pct) }]} />
                <div class="sm-note">VRAM {gpu().vram_used_gb ?? '—'} / {gpu().vram_total_gb ?? '—'} GB{gpu().power_w != null ? ` · ${Math.round(gpu().power_w)} W` : ''}{gpu().temp_c != null ? ` · ${Math.round(gpu().temp_c)} °C` : ''}</div>
              </Show>
            </section>
            {/* Disco y red */}
            <section class="sm-card">
              <h3>{t('sm.io')}</h3>
              <LineChart label={t('sm.disk')} height={52} max={disk().max} fmt={fmtRate} series={disk().list} />
              <LineChart label={t('sm.net')} height={52} max={net().max} fmt={fmtRate} series={net().list} />
            </section>
          </div>

          {/* Temperaturas y batería */}
          <section class="sm-card">
            <h3>{t('sm.temps')}</h3>
            <Show when={last().temps.length} fallback={<div class="sm-note">{t('sm.no_sensor')} — <a href="#sm-ext" onClick={(e) => { e.preventDefault(); document.getElementById('sm-ext')?.scrollIntoView({ block: 'center' }) }}>{t('sm.connect_ext')}</a></div>}>
              <div class="sm-temps">
                <For each={last().temps}>{(x) => <span class={`sm-temp ${hot(x.c)}`}><i>{x.name}</i><b>{Math.round(x.c)} °C</b>{x.c >= 80 ? <em>{x.c >= 95 ? ' ▲▲' : ' ▲'}</em> : null}</span>}</For>
              </div>
            </Show>
            <Show when={last().battery}>
              <div class="sm-batt">
                <span>{t('sm.battery')}: <b>{last().battery.pct} %</b> · {last().battery.plugged ? t('sm.charging') : t('sm.on_batt')}</span>
                <span class="sm-mini-t" style="max-width:160px"><span class="sm-mini-f" classList={{ hi: last().battery.pct <= 15 && !last().battery.plugged }} style={{ width: `${last().battery.pct}%` }} /></span>
              </div>
            </Show>
          </section>

          {/* Ollama */}
          <section class="sm-card">
            <h3><span class={`sm-dot sm-dot-${ollamaState()}`} aria-hidden="true" />Ollama <small>{info()?.ollama || ''}</small></h3>
            <Show when={ollama()?.reachable} fallback={<div class="sm-note">{t('sys.val_offline')}</div>}>
              <Show when={(ollama().models || []).length} fallback={<div class="sm-note">{t('sm.none_loaded')}</div>}>
                <For each={ollama().models}>{(m) => <div class="sheet-kv"><span>{m.model}</span><b>{fmtBytes(m.vram)} VRAM · {m.gpu_pct ?? '—'} % {t('sm.on_gpu')}{m.context ? ` · ctx ${m.context}` : ''}</b></div>}</For>
              </Show>
            </Show>
            <Show when={(info()?.accel?.notes || []).length}>
              <For each={info().accel.notes}>{(n) => <div class={`sm-note${n.severity === 'warn' ? ' warn' : ''}`}>{t('sm.accel_' + n.code).replace('{ram}', n.ram_gb ?? '').replace('{th}', n.threshold_gb ?? '').replace('{n}', n.n ?? '')}</div>}</For>
            </Show>
            <InferenceHealth />
            <AgentHealth />
          </section>

          {/* Información del equipo */}
          <section class="sm-card">
            <h3>{t('sm.static')}</h3>
            <Show when={info()}>
              <StatRow label={t('sm.lbl_machine')} value={t('sm.kind_' + (info().machine?.kind || 'generic')) + (info().machine?.vm ? ' · VM' : '')} />
              <StatRow label="OS" value={`${info().os} (${info().arch})`} />
              <StatRow label="CPU" value={`${(info().cpu.model || '—').slice(0, 34)} · ${info().cpu.cores}/${info().cpu.threads}`} />
              <StatRow label="RAM" value={`${info().ram_total_gb} GB`} />
              <StatRow label="GPU" value={info().gpus?.length ? info().gpus.map((g) => `${g.name} (${g.vram_gb} GB)`).join(', ') : t('sm.cpu_only')} />
              <Show when={info().disk}><StatRow label={t('sm.lbl_disk')} value={`${info().disk.free_gb} / ${info().disk.total_gb} GB`} /></Show>
            </Show>
            <button class="btn btn-glass" style="margin-top:10px;font-size:var(--fs-sm)" onClick={copySupport}>{copied() ? t('sm.copied') : t('sm.copy')}</button>
            <div class="sm-note">{t('sm.copy_note')}</div>
          </section>

          {/* Procesos (solo los de Andromeda y Ollama) */}
          <section class="sm-card">
            <h3>{t('sm.procs')}</h3>
            <Show when={procs()} fallback={<button class="btn btn-glass" style="font-size:var(--fs-sm)" onClick={loadProcs}>{t('sm.show_procs')}</button>}>
              <For each={procs()}>{(p) => <div class="sheet-kv"><span>{p.name} <small>#{p.pid}</small></span><b>{fmtBytes(p.rss)} · {Math.round(p.cpu)} %</b></div>}</For>
              <button class="btn btn-glass" style="margin-top:8px;font-size:var(--fs-sm)" onClick={loadProcs}>{t('sm.refresh')}</button>
            </Show>
            <div class="sm-note">{t('sm.procs_note')}</div>
          </section>

          {/* Monitor externo */}
          <section class="sm-card" id="sm-ext">
            <h3>{t('sm.connect_ext')}</h3>
            <div class="sm-note">{t('sm.ext_help')}</div>
            <div class="sm-ext">
              <input type="number" min="1024" max="65535" placeholder="8085" value={portDraft()} onInput={(e) => setPortDraft(e.currentTarget.value)} aria-label={t('sm.ext_port')} />
              <button class="btn btn-primary" style="font-size:var(--fs-sm)" onClick={testExt}>{t('sm.ext_test')}</button>
              <Show when={extMonitorPort()}><button class="btn btn-glass" style="font-size:var(--fs-sm)" onClick={forgetExt}>{t('sm.ext_forget')}</button></Show>
            </div>
            <Show when={extMsg()}><div class="sm-note" classList={{ bad: !extMsg().ok }} role="status">{extMsg().text}</div></Show>
          </section>

          {/* Avanzado: lo que ya había */}
          <details class="sm-adv">
            <summary>{t('sm.advanced')}</summary><div class="disclosure-grid"><div>
            <Show when={live() || vramPlan() || hw()}>
              <div class="settings-section">
                <div class="settings-section-title">{t('sys.hardware')}</div>
                <StatRow label="Tier" value={`T${hw()?.max_tier ?? '?'}`} />
                <StatRow label={t('sys.lbl_accel')} value={hw()?.acceleration?.toUpperCase() || '—'} />
              </div>
            </Show>
          {/* Política activa — solo Pro (orquestación multi-IA) */}
          <Show when={pol() && isPro()}>
            <div class="settings-section">
              <div class="settings-section-title">{t('sys.policy')}</div>
              <StatRow label={t('sys.lbl_parallel_max')} value={pol()?.max_parallel} />
              <StatRow label={t('sys.lbl_quant')}  value={pol()?.recommended_quant} />
              <StatRow label={t('sys.lbl_ctx_max')}      value={`${pol()?.max_context_tokens?.toLocaleString()} tokens`} />
              <StatRow label={t('sys.lbl_verifier')} value={pol()?.can_run_verifier ? t('sys.val_yes') : t('sys.val_no')} ok={pol()?.can_run_verifier} />
            </div>
          </Show>

          {/* VRAM disponible para IAs — solo Pro (en Lite es 1 IA) */}
          <Show when={vramPlan() && isPro()}>
            <div class="settings-section">
              <div class="settings-section-title">{t('sys.parallel')}</div>
              <StatRow label={t('sys.lbl_vram_free')} value={`${vramPlan()?.vram_free_gb?.toFixed(1)} GB`} />
              <For each={['1','2','3','4']}>
                {(n) => {
                  const plan = vramPlan()?.plans?.[n]
                  return (
                    <StatRow
                      label={`${n} IA${n > '1' ? 's'  : ''} simultánea${n > '1' ? 's' : ''}`}
                      value={plan?.feasible ? `✓ ${plan.vram_needed_gb?.toFixed(1)}GB` : `✗ necesita ${plan?.vram_needed_gb?.toFixed(1)}GB`}
                      ok={plan?.feasible}
                    />
                  )
                }}
              </For>
            </div>
          </Show>

          {/* Links útiles — herramientas técnicas, solo Pro */}
          <Show when={isPro()}>
          <div class="settings-section">
            <div class="settings-section-title">{t('sys.shortcut')}</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;padding-top:4px">
              {[
                { label:'API Docs', url:'/docs' },
                { label:'Health', url:'/api/health' },
                { label:'MLOps', url:'/api/mlops/summary' },
                { label:'Traces', url:'/api/traces' },
              ].map(({ label, url }) => (
                <a
                  href={url}
                  target="_blank" rel="noopener noreferrer"
                  style="padding:5px 10px;border-radius:var(--r-xs);background:var(--hover-surface);border:1px solid var(--glass-border);color:var(--text-2);font-size:var(--fs-xs);text-decoration:none;transition:var(--control-transition)"
                  onMouseEnter={e => { e.currentTarget.style.background='var(--glass-hi)'; e.currentTarget.style.color='var(--text-1)' }}
                  onMouseLeave={e => { e.currentTarget.style.background='var(--hover-surface)'; e.currentTarget.style.color='var(--text-2)' }}
                >
                  {label} ↗
                </a>
              ))}
            </div>
          </div>
          </Show>
          </div></div></details>
        </Show>
      </div>
    </div>
    </Portal>
  )
}
