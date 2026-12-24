/**
 * ADV-DIAG · «Diagnóstico avanzado» (temporal, se quita antes de publicar la 1.2 con scripts/remove_advanced_diagnostics.sh).
 * Interfaz nativa de Lite: sus componentes (seg, kpi, card, g-table, btn) y 4 apartados: Estado, Uso real, Pruebas y Hallazgos.
 * Los datos se refrescan en su sitio (sin vaciar la pantalla) y solo mientras el apartado está a la vista.
 */
import Icon from '../Icon.jsx'
import { createSignal, createMemo, For, Show, onCleanup, onMount } from 'solid-js'
import { Portal } from 'solid-js/web'
import { Toggle } from '../SettingControls.jsx'
import axios from 'axios'
import { ta } from './i18n.js'
import { saveTextFile } from '../../services/download.js'
import { renderMarkdown } from '../../services/markdown.js'
import { advSection, setAdvSection, advRun, setAdvRun, advNewReport, setAdvNewReport } from './nav.js'
import './advanced.css'

const B = '/api/advdiag'
const get = async (p) => (await axios.get(B + p)).data
const post = async (p, body) => (await axios.post(B + p, body ?? {})).data
const errMsg = (e) => e?.response?.data?.error || e?.message || ta('error')
const TERMINAL = new Set(['COMPLETED', 'CANCELLED', 'FAILED'])

const fmt = (v, nd = 0) => (v == null || Number.isNaN(v) ? '—' : Number(v).toLocaleString(undefined, { maximumFractionDigits: nd, minimumFractionDigits: nd }))
const pct = (v) => (v == null ? '—' : `${Math.round(v * 100)} %`)
const dur = (s) => (s == null ? '—' : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`)
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—')

/** Sondeo que solo corre con la pestaña visible; conserva el último dato mientras llega el siguiente (nada parpadea). */
function poll(fn, ms) {
  let t, alive = true
  const tick = async () => { if (alive && document.visibilityState === 'visible') { try { await fn() } catch { /* se conserva el último dato */ } } if (alive) t = setTimeout(tick, ms) }
  tick()
  onCleanup(() => { alive = false; clearTimeout(t) })
}

function Seg(props) {
  return (
    <div class="seg" role="tablist" aria-label={props.label}>
      <For each={props.items}>{([id, name]) => (
        <button class="seg-b" classList={{ on: props.value === id }} role="tab" tabindex={props.value === id ? 0 : -1} aria-selected={props.value === id} onClick={() => props.onChange(id)}>{name}</button>
      )}</For>
    </div>
  )
}

function Kpi(props) {
  return (
    <div class="kpi-card">
      <div class="kpi-label">{props.label}</div>
      <Show when={props.small} fallback={<div class="kpi-val">{props.value}</div>}><div class="adv-kpi-val-sm">{props.value}</div></Show>
      <Show when={props.note}><div class="adv-kpi-note">{props.note}</div></Show>
    </div>
  )
}

// ── Estado ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
function Status(props) {
  const [s, setS] = createSignal(null)
  poll(async () => setS(await get('/status')), 5000)
  const ol = () => s()?.ollama
  return (
    <Show when={s()} fallback={<div class="adv-muted">…</div>}>
      <div class="kpi-grid">
        <Kpi label={ta('lite')} value={`v${s().lite.version || '?'}`} note={[s().lite.os, s().lite.uptime_s != null ? ta('up', { h: dur(s().lite.uptime_s) }) : ''].filter(Boolean).join(' · ')} />
        <Kpi label={ta('ollama')} small value={<><span class={'adv-dot ' + (ol().reachable ? 'ok' : 'bad')} />{ol().reachable ? (ol().loaded.length ? ol().loaded.map((m) => m.name).join(', ') : ta('none_loaded')) : ta('ollama_down')}</>}
          note={ol().reachable ? [ol().version ? 'v' + ol().version : '', ...ol().loaded.map((m) => `${m.vram_gb} GB VRAM`)].filter(Boolean).join(' · ') : ''} />
        <Kpi label={ta('api')} value={<>{fmt(s().lite.api_health_ms.p50, 0)}<span class="adv-unit"> ms</span></>} note={ta('api_note', { n: s().lite.api_health_ms.n })} />
        <Kpi label={ta('memory')} value={s().memory ? `${fmt(s().memory.used_gb, 1)} / ${fmt(s().memory.total_gb, 0)} GB` : '—'} small note={s().memory ? ta('cpu', { p: fmt(s().memory.cpu_pct, 0) }) : ''} />
      </div>
      <Show when={s().tests_running.length}>
        <div class="card adv-card adv-row"><span><span class="adv-dot warn" />{ta('running_test')}</span><button class="btn btn-glass btn-xs" onClick={() => props.go('tests')}>{ta('view')}</button></div>
      </Show>
      <div class="adv-grid2">
        <div class="card adv-card">
          <h4>{ta('errors')} · {s().errors_24h.count ?? '—'}</h4>
          <Show when={s().errors_24h.logging !== false} fallback={<div class="adv-muted">{ta('errors_off')}</div>}>
            <Show when={s().errors_24h.last?.length} fallback={<div class="adv-muted">{ta('no_errors')}</div>}>
              <ul class="adv-list"><For each={s().errors_24h.last}>{(e) => <li><span>{e.event}</span><span class="adv-muted">{e.category}</span></li>}</For></ul>
            </Show>
          </Show>
        </div>
        <div class="card adv-card">
          <h4>{ta('selftest')}</h4>
          <Show when={s().selftest} fallback={<div class="adv-muted">{ta('selftest_none')}</div>}>
            <div class="adv-kpi-val-sm u-mt0">{s().selftest.total ? ta('selftest_ok', { ok: s().selftest.ok, total: s().selftest.total }) : s().selftest.id}</div>
            <div class="adv-kpi-note">{when(s().selftest.ts)}</div>
          </Show>
        </div>
      </div>
    </Show>
  )
}

// ── Uso real ────────────────────────────────────────────────────────────────────────────────────────────────────────────
function Usage() {
  const [range, setRange] = createSignal('7d')
  const [u, setU] = createSignal(null)
  const [err, setErr] = createSignal('')
  const load = async () => { try { setU(await get('/usage?range=' + range())); setErr('') } catch (e) { setErr(errMsg(e)) } }
  onMount(load)
  const rows = createMemo(() => Object.entries(u()?.modelos || {}).sort((a, b) => b[1].turnos - a[1].turnos))
  const q = () => u()?.calidad?.overall
  return (
    <>
      <div class="adv-row adv-sub">
        <span class="section-sub u-m0">{ta('usage_intro')}</span>
        <Seg label={ta('s_usage')} value={range()} onChange={(r) => { setRange(r); load() }} items={[['24h', ta('h24')], ['7d', ta('d7')], ['30d', ta('d30')]]} />
      </div>
      <Show when={err()}><div class="adv-err">{err()}</div></Show>
      <Show when={u()}>
        <div class="kpi-grid">
          <Kpi label={ta('turns')} value={fmt(u().turnos)} />
          <Kpi label={ta('feedback')} small value={q()?.n ? (q().enough && q().ci ? ta('feedback_rate', { rate: q().rate, lo: q().ci[0], hi: q().ci[1], n: q().n }) : ta('feedback_few', { up: q().up, down: q().down })) : '—'} />
        </div>
        <div class="card adv-card adv-scroll">
          <Show when={rows().length} fallback={<div class="adv-muted">{u().error || ta('no_usage')}</div>}>
            <table class="g-table">
              <thead><tr><th>{ta('model')}</th><th class="adv-num">{ta('turns')}</th><th class="adv-num">{ta('p50')}</th><th class="adv-num">{ta('p95')}</th>
                <th class="adv-num">{ta('toks')}</th><th class="adv-num">{ta('tools_failed')}</th><th class="adv-num">{ta('cancelled')}</th><th class="adv-num">{ta('llm_errors')}</th></tr></thead>
              <tbody><For each={rows()}>{([name, m]) => (
                <tr><td>{name}</td><td class="adv-num">{m.turnos}</td><td class="adv-num">{fmt(m.pared_s_p50, 1)} s</td><td class="adv-num">{fmt(m.pared_s_p95, 1)} s</td>
                  <td class="adv-num">{fmt(m.tok_s_gen, 1)}</td><td class="adv-num" title={Object.entries(m.herr_con_fallos || {}).map(([k, v]) => `${k} ×${v}`).join(', ')}>{pct(m.herr_fallidas_pct)} <span class="adv-muted">({m.herr_fallidas}/{m.llamadas_herramienta})</span></td>
                  <td class="adv-num">{pct(m.cancelados_pct)}</td><td class="adv-num">{pct(m.llm_fallidas_pct)}</td></tr>
              )}</For></tbody>
            </table>
          </Show>
        </div>
        <Show when={u().senales?.length}>
          <div class="card adv-card"><h4>{ta('signals')}</h4>
            <ul class="adv-list"><For each={u().senales}>{(h) => <li><span><span class={'adv-sev ' + h.sev}>{ta('sev_' + h.sev)}</span> {h.modelo}: {h.hallazgo}</span><span class="adv-muted">{h.evidencia}</span></li>}</For></ul>
          </div>
        </Show>
      </Show>
    </>
  )
}

// ── Pruebas ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
const LEVELS = ['quick', 'standard', 'full', 'max']

function ModelPicker(props) {
  return (
    <div class="adv-field"><div class="adv-label">{props.label}</div>
      <Show when={props.items.length} fallback={<div class="adv-muted">{props.empty}</div>}>
        <div class="adv-chips"><For each={props.items}>{(x) => (
          <button class="adv-chip" classList={{ on: props.sel.includes(x.name) }} onClick={() => props.toggle(x.name)}>
            {x.name}<Show when={x.params || x.size_gb > 0}><small>{[x.params, x.size_gb > 0 ? `${x.size_gb} GB` : ''].filter(Boolean).join(' · ')}</small></Show>
          </button>)}</For></div>
      </Show>
    </div>
  )
}

function SuitePicker(props) {
  const all = () => props.ids.every((id) => props.sel.includes(id))
  return (
    <div class="adv-field"><div class="adv-label adv-cap-row"><span>{props.label}</span>
      <button class="adv-link" onClick={() => props.setAll(all() ? [] : [...props.ids])}>{all() ? ta('none') : ta('all_suites')}</button></div>
      <div class="adv-suites"><For each={props.ids}>{(id) => (
        <button class="adv-suite" classList={{ on: props.sel.includes(id) }} aria-pressed={props.sel.includes(id)} onClick={() => props.toggle(id)}>
          <b>{ta('suite_' + id)}</b><span>{ta('why_' + id)}</span>
        </button>)}</For></div>
    </div>
  )
}

const stateDot = (s) => (s === 'COMPLETED' ? 'ok' : s === 'RUNNING' ? 'warn' : 'bad')

function RunDetail(props) {
  const d = () => props.d
  const llm = () => d().summary.filter((x) => x.kind === 'llm' || x.kind === 'lite')
  const emb = () => d().summary.filter((x) => x.kind === 'embed')
  const embDetail = (x) => {
    const e = x.extra || {}
    if (x.suite === 'e_retrieval' || x.suite === 'e_crosslang') return `recall@1 ${pct(e.recall1)} · recall@3 ${pct(e.recall3)} · MRR ${fmt(e.mrr, 2)}`
    if (x.suite === 'e_separation') return `margen ${fmt(e.margin, 2)} · umbral ${e.suggested_threshold ?? '—'}`
    if (x.suite === 'e_long') return `${fmt(e.short, 2)} → ${fmt(e.long, 2)}`
    if (x.suite === 'e_noise') return `recall@1 ${pct(e.recall1_noisy)}`
    if (x.suite === 'e_chunking') return Object.entries(e.by_size || {}).map(([k, v]) => `${k}: ${pct(v.recall1)}`).join(' · ') + ` → ${e.best_chunk_chars ?? '—'}`
    if (x.suite === 'e_speed') return `${e.dim ? 'dim ' + e.dim + ' · ' : ''}${fmt(x.tok_s_p50, 1)} /s · ${fmt((x.load_ms || 0) / 1000, 1)} s`
    return ''
  }
  return (
    <>
      <div class="adv-row"><h4 class="u-m0"><span class={'adv-dot ' + stateDot(d().state)} />{ta('st_' + d().state)} · {when(d().created)}</h4>
        <Show when={d().state === 'RUNNING'}><button class="btn btn-glass btn-xs" onClick={() => props.cancel(d().id)}>{ta('cancel')}</button></Show></div>
      <Show when={d().state === 'RUNNING'}>
        <div class="adv-bar"><i style={{ width: `${Math.min(100, (100 * (d().done || 0)) / (d().total || 1))}%` }} /></div>
        <div class="adv-muted">{ta('progress', { done: d().done || 0, total: d().total })}{d().live?.model ? ` · ${d().live.model} · ${ta('suite_' + d().live.suite)}` : ''}</div>
      </Show>
      <Show when={d().error}><div class="adv-err">{d().error}</div></Show>
      <Show when={llm().length}>
        <table class="g-table u-mt10">
          <thead><tr><th>{ta('model')}</th><th>{ta('suite')}</th><th class="adv-num">{ta('passed')}</th><th class="adv-num">{ta('ttft')}</th><th class="adv-num">{ta('toks')}</th><th class="adv-num">{ta('load')}</th><th>{ta('fails')}</th></tr></thead>
          <tbody><For each={llm()}>{(x) => (
            <tr><td class="adv-nw">{x.model === 'andromeda/auto' ? ta('auto_router') : x.model}</td><td>{ta('suite_' + x.suite)}</td>
              <td class="adv-num">{x.suite === 'speed' || x.suite === 'a_routing' ? '—' : x.rate != null ? <span classList={{ 'adv-pill-ok': x.rate >= 0.75, 'adv-pill-warn': x.rate < 0.75 && x.rate >= 0.5, 'adv-pill-bad': x.rate < 0.5 }}>{pct(x.rate)} <span class="adv-muted">({x.passed}/{x.graded})</span></span> : x.suite === 'speed' ? '—' : <span class="adv-pill-warn" title={x.error_samples.join('\n')}><Icon name="warning" size={12} /> {x.errors}</span>}</td>
              <td class="adv-num">{x.ttft_p50 != null ? `${fmt(x.ttft_p50)} ms` : '—'}</td><td class="adv-num">{fmt(x.tok_s_p50, 1)}</td>
              <td class="adv-num">{x.load_ms ? `${fmt(x.load_ms / 1000, 1)} s` : '—'}</td>
              <td class="adv-muted" style="max-width:320px" title={(x.fail_samples || []).map((f) => `${f.case} · ${f.detail}\n«${f.answer}»`).join('\n\n')}>
                {x.suite === 'a_routing' ? (x.cases || []).map((c) => `${c.case} → ${c.model_used || '?'}${c.power_tier != null ? ' · ' + c.power_tier : ''}`).join(' · ')
                  : x.suite === 'ctx_ladder' ? (x.cases || []).map((c) => `${c.num_ctx}: ${c.passed === c.graded ? '✓' : '✗'}${c.vram_gb != null ? ' ' + c.vram_gb + ' GB' : ''}`).join(' · ')
                    : x.fails.slice(0, 2).join(' · ') || x.error_samples.slice(0, 1).join('') || '—'}</td></tr>
          )}</For></tbody>
        </table>
      </Show>
      <Show when={emb().length}>
        <table class="g-table u-mt10">
          <thead><tr><th>{ta('model')}</th><th>{ta('suite')}</th><th class="adv-num">{ta('passed')}</th><th>{ta('evidence')}</th></tr></thead>
          <tbody><For each={emb()}>{(x) => (
            <tr><td class="adv-nw">{x.model}</td><td>{ta('suite_' + x.suite)}</td>
              <td class="adv-num">{x.rate != null ? <span classList={{ 'adv-pill-ok': x.rate >= 0.75, 'adv-pill-bad': x.rate < 0.75 }}>{x.rate >= 0.75 ? '✓' : '✗'}</span> : x.errors ? <span class="adv-pill-warn"><Icon name="warning" size={12} label={ta('errors')} /></span> : '—'}</td>
              <td class="adv-muted">{x.errors && !x.graded ? x.error_samples.join(' · ') : embDetail(x)}</td></tr>
          )}</For></tbody>
        </table>
      </Show>
      <Show when={d().findings?.length}>
        <h4 class="u-my16-8">{ta('run_findings')}</h4>
        <ul class="adv-list"><For each={d().findings}>{(f) => <li><span><span class={'adv-sev ' + f.severity}>{ta('sev_' + f.severity)}</span> {f.title}</span><span class="adv-muted" style="max-width:45%">{f.proposal}</span></li>}</For></ul>
      </Show>
    </>
  )
}

function Tests() {
  const [m, setM] = createSignal(null)
  const [sel, setSel] = createSignal({ llms: [], embeds: [], llm_suites: ['speed', 'instructions', 'tools', 'rag', 'abstain', 'rag_lite'], embed_suites: ['e_speed', 'e_retrieval', 'e_separation'],
    lite_suites: ['a_basics', 'a_language', 'a_history', 'a_routing'], level: 'standard', api: true })
  const [items, setItems] = createSignal([])
  const [detail, setDetail] = createSignal(null)
  const [busy, setBusy] = createSignal('')
  const [err, setErr] = createSignal('')
  const [app, setApp] = createSignal({})
  const toggle = (k, v) => setSel((s) => ({ ...s, [k]: s[k].includes(v) ? s[k].filter((x) => x !== v) : [...s[k], v] }))
  const loadList = async () => { const r = await get('/tests'); setItems(r.items); if (!advRun() && r.items[0]) setAdvRun(r.items[0].id) }
  onMount(async () => {
    try { const r = await get('/models'); setM(r); if (r.error) setErr(r.error) } catch (e) { setErr(errMsg(e)) }
    try { await loadList(); setApp(await get('/app-tests')) } catch { /* se reintenta en el sondeo */ }
  })
  poll(async () => {
    const running = items().some((x) => x.state === 'RUNNING')
    if (running || !items().length) await loadList()
    if (advRun() && (!detail() || detail().id !== advRun() || detail().state === 'RUNNING')) setDetail(await get('/tests/' + advRun()))
  }, 1500)
  const running = () => items().some((x) => x.state === 'RUNNING')
  const canRun = () => !running() && ((sel().llms.length && (sel().llm_suites.length || sel().lite_suites.length)) || (sel().embeds.length && sel().embed_suites.length))
  const run = async () => {
    setBusy('run'); setErr('')
    const s = sel()
    const body = { level: s.level, llms: s.llms, embeds: s.embeds, llm_suites: s.llms.length ? s.llm_suites : [], embed_suites: s.embeds.length ? s.embed_suites : [],
      lite_suites: s.llms.length ? s.lite_suites : [] }
    try {
      if (s.api) {                                         // la API se mide antes, con Lite en reposo (si no, el banco la falsearía)
        for (const k of ['sweep', 'blocking']) { setBusy('run-' + k); const r = await post('/app-tests/' + k); setApp((a) => ({ ...a, [k]: r })) }
      }
      const c = await post('/tests', body); setAdvRun(c.id); setDetail(null); await loadList()
    } catch (e) { setErr(errMsg(e)) }
    setBusy('')
  }
  const cancel = async (id) => { try { await post(`/tests/${id}/cancel`); await loadList() } catch (e) { setErr(errMsg(e)) } }
  const appRun = async (k) => { setBusy(k); try { const r = await post('/app-tests/' + k); setApp((a) => ({ ...a, [k]: r })) } catch (e) { setErr(errMsg(e)) } setBusy('') }
  return (
    <>
      <Show when={err()}><div class="adv-err u-mb10">{err()}</div></Show>
      <div class="card adv-card">
        <h4>{ta('new_test')}</h4>
        <Show when={m()} fallback={<div class="adv-muted">…</div>}>
          <div class="adv-grid2">
            <div>
              <ModelPicker label={ta('llm_models')} items={m().llms} sel={sel().llms} toggle={(v) => toggle('llms', v)} empty={ta('no_llm')} />
              <Show when={sel().llms.length}>
                <SuitePicker label={ta('llm_tests')} ids={Object.keys(m().llm_suites || {})} sel={sel().llm_suites} toggle={(v) => toggle('llm_suites', v)} setAll={(v) => setSel((x) => ({ ...x, llm_suites: v }))} />
                <SuitePicker label={ta('lite_tests')} ids={Object.keys(m().lite_suites || {})} sel={sel().lite_suites} toggle={(v) => toggle('lite_suites', v)} setAll={(v) => setSel((x) => ({ ...x, lite_suites: v }))} />
              </Show>
            </div>
            <div>
              <ModelPicker label={ta('embed_models')} items={m().embeds} sel={sel().embeds} toggle={(v) => toggle('embeds', v)} empty={ta('no_embed')} />
              <Show when={sel().embeds.length}><SuitePicker label={ta('embed_tests')} ids={Object.keys(m().embed_suites || {})} sel={sel().embed_suites} toggle={(v) => toggle('embed_suites', v)} setAll={(v) => setSel((x) => ({ ...x, embed_suites: v }))} /></Show>
            </div>
          </div>
          <div class="adv-row u-mt6">
            <div class="adv-tools">
              <Seg label={ta('level')} value={sel().level} onChange={(l) => setSel((s) => ({ ...s, level: l }))} items={LEVELS.map((k) => [k, ta('lvl_' + k)])} />
              <label class="adv-check"><input type="checkbox" checked={sel().api} onChange={(e) => setSel((x) => ({ ...x, api: e.currentTarget.checked }))} /> {ta('with_api')}</label>
              <span class="adv-muted">{ta('note_one_llm')}</span>
            </div>
            <button class="btn btn-primary" disabled={!canRun() || busy().startsWith('run')} onClick={run} title={canRun() ? '' : ta('pick')}>{busy() === 'run-sweep' || busy() === 'run-blocking' ? ta('measuring_api') : busy() === 'run' ? '…' : ta('run')}</button>
          </div>
        </Show>
      </div>

      <div class="adv-grid2" style="grid-template-columns:minmax(220px,280px) 1fr">
        <div class="card adv-card"><h4>{ta('history')}</h4>
          <Show when={items().length} fallback={<div class="adv-muted">{ta('no_history')}</div>}>
            <ul class="adv-list"><For each={items()}>{(c) => (
              <li class="adv-hist" classList={{ on: advRun() === c.id }} onClick={() => { setAdvRun(c.id); setDetail(null) }}>
                <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"><span class={'adv-dot ' + stateDot(c.state)} />{[...c.config.llms, ...c.config.embeds].join(', ')}</span>
                <span class="adv-muted" style="white-space:nowrap">{when(c.created)}</span>
              </li>)}</For></ul>
          </Show>
        </div>
        <div class="card adv-card adv-scroll">
          <Show when={detail()} fallback={<div class="adv-muted">{items().length ? '…' : ''}</div>}><RunDetail d={detail()} cancel={cancel} /></Show>
        </div>
      </div>

      <div class="card adv-card"><h4>{ta('app_tests')}</h4>
        <div class="adv-grid2">
          <div>
            <div class="adv-row"><div><b>{ta('sweep')}</b><div class="adv-muted">{ta('sweep_desc')}</div></div>
              <button class="btn btn-glass btn-xs" disabled={busy() === 'sweep'} onClick={() => appRun('sweep')}>{busy() === 'sweep' ? '…' : ta('measure')}</button></div>
            <Show when={app().sweep}>
              <table class="g-table u-mt8"><thead><tr><th>{ta('route')}</th><th>{ta('codes')}</th><th class="adv-num">p50</th><th class="adv-num">{ta('max')}</th></tr></thead>
                <tbody><For each={app().sweep.rows}>{(r) => <tr><td>{r.route}{r.heavy ? <span class="adv-muted"> · {ta('heavy')}</span> : ''}</td><td>{Object.entries(r.codes).map(([k, v]) => `${k}×${v}`).join(' ')}</td><td class="adv-num">{fmt(r.p50)} ms</td><td class="adv-num">{fmt(r.max)} ms</td></tr>}</For></tbody></table>
            </Show>
          </div>
          <div>
            <div class="adv-row"><div><b>{ta('blocking')}</b><div class="adv-muted">{ta('blocking_desc')}</div></div>
              <button class="btn btn-glass btn-xs" disabled={busy() === 'blocking'} onClick={() => appRun('blocking')}>{busy() === 'blocking' ? '…' : ta('measure')}</button></div>
            <Show when={app().blocking}><div class="adv-kpi-val-sm">{ta('blocking_res', { a: fmt(app().blocking.base_p50), b: fmt(app().blocking.load_p50) })}</div></Show>
          </div>
        </div>
      </div>
    </>
  )
}

// ── Informes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
const SECTION_IDS = ['findings', 'env', 'usage', 'tests_llm', 'tests_andromeda', 'tests_embed', 'api', 'errors', 'lite_config', 'raw']
const DAY = 86400
const isoDay = (ts) => new Date(ts * 1000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)
const dayTs = (s, end) => (s ? Math.floor(new Date(s + (end ? 'T23:59:59' : 'T00:00:00')).getTime() / 1000) : null)

function NewReport(props) {
  const now = Math.floor(Date.now() / 1000)
  const [preset, setPreset] = createSignal('7d')
  const [from, setFrom] = createSignal(isoDay(now - 7 * DAY))
  const [to, setTo] = createSignal(isoDay(now))
  const [secs, setSecs] = createSignal([...SECTION_IDS])
  const [dateOn, setDateOn] = createSignal(false)                     // filtrar por fecha: opcional, apagado por defecto
  const inRange = (r) => !dateOn() || (r.created >= dayTs(from()) && r.created <= dayTs(to(), true))
  const visibleRuns = createMemo(() => props.runs.filter(inRange))
  const [runs, setRuns] = createSignal(null)                         // null = todas las del periodo
  const chosenRuns = () => runs() ?? visibleRuns().map((r) => r.id)
  const [note, setNote] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const [err, setErr] = createSignal('')
  const [closing, setClosing] = createSignal(false)
  const close = () => { setClosing(true); setTimeout(props.onClose, 200) }
  const setP = (p) => {
    setPreset(p)
    if (p !== 'custom') { setFrom(isoDay(now - { '24h': 1, '7d': 7, '30d': 30, all: 3650 }[p] * DAY)); setTo(isoDay(now)); setRuns(null) }
  }
  const flip = (arr, v) => (arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v])
  const go = async () => {
    setBusy(true); setErr('')
    const body = { sections: secs(), runs: chosenRuns().filter((id) => visibleRuns().some((r) => r.id === id)), note: note(),
      ...(dateOn() ? { since: dayTs(from()), until: dayTs(to(), true) } : { range: 'all' }) }
    try { const r = await post('/reports', body); props.onCreated(r.id); close() } catch (e) { setErr(errMsg(e)) }
    setBusy(false)
  }
  onMount(() => { const k = (e) => e.key === 'Escape' && close(); window.addEventListener('keydown', k); onCleanup(() => window.removeEventListener('keydown', k)) })
  return (
    <Portal>
      <div class="adv-sheet-back" classList={{ closing: closing() }} onMouseDown={(e) => e.target === e.currentTarget && close()}>
        <div class="adv-sheet" role="dialog" aria-modal="true" aria-label={ta('new_report')}>
          <div class="adv-sheet-head">
            <div><h3>{ta('new_report')}</h3><p>{ta('for_claude')}</p></div>
          </div>
          <div class="adv-sheet-body">
            <div class="set-cap">{ta('period')}</div>
            <div class="set-row adv-row-click" onClick={() => { setDateOn(!dateOn()); setRuns(null) }}>
              <div class="set-row-text"><div class="set-row-title">{ta('date_filter')}</div><div class="set-row-desc">{dateOn() ? ta('date_filter_on') : ta('date_filter_off')}</div></div>
              <div class="set-row-ctl"><Toggle checked={dateOn()} onChange={() => { setDateOn(!dateOn()); setRuns(null) }} label={ta('date_filter')} /></div></div>
            <Show when={dateOn()}>
            <div class="adv-reveal">
            <div class="set-row"><div class="set-row-text"><div class="set-row-title">{ta('period')}</div></div>
              <div class="set-row-ctl"><Seg label={ta('period')} value={preset()} onChange={setP} items={[['24h', ta('h24')], ['7d', ta('d7')], ['30d', ta('d30')], ['all', ta('all')], ['custom', ta('custom')]]} /></div></div>
            <div class="set-row"><div class="set-row-text"><div class="set-row-title">{ta('from')}</div></div>
              <div class="set-row-ctl"><input class="adv-date" type="date" value={from()} max={to()} onInput={(e) => { setFrom(e.currentTarget.value); setPreset('custom'); setRuns(null) }} /></div></div>
            <div class="set-row"><div class="set-row-text"><div class="set-row-title">{ta('to')}</div></div>
              <div class="set-row-ctl"><input class="adv-date" type="date" value={to()} min={from()} onInput={(e) => { setTo(e.currentTarget.value); setPreset('custom'); setRuns(null) }} /></div></div>
            </div>
            </Show>

            <div class="set-cap adv-cap-row"><span>{ta('runs_lbl')} · {chosenRuns().filter((id) => visibleRuns().some((r) => r.id === id)).length}/{visibleRuns().length}</span>
              <Show when={visibleRuns().length}><button class="adv-link" onClick={() => setRuns(chosenRuns().length === visibleRuns().length ? [] : null)}>{chosenRuns().length === visibleRuns().length ? ta('none') : ta('all_runs')}</button></Show></div>
            <Show when={visibleRuns().length} fallback={<div class="set-row"><div class="set-row-text"><div class="set-row-desc">{ta('no_runs_range')}</div></div></div>}>
              <For each={visibleRuns()}>{(r) => (
                <div class="set-row adv-row-click" onClick={() => setRuns(flip(chosenRuns(), r.id))}>
                  <div class="set-row-text"><div class="set-row-title">{[...r.config.llms, ...r.config.embeds].join(', ')}</div>
                    <div class="set-row-desc">{when(r.created)} · {[...r.config.llm_suites, ...(r.config.lite_suites || []), ...r.config.embed_suites].map((s) => ta('suite_' + s)).join(', ')} · {ta('lvl_' + r.config.level)}{r.state !== 'COMPLETED' ? ` · ${ta('st_' + r.state)}` : ''}</div></div>
                  <div class="set-row-ctl"><Toggle checked={chosenRuns().includes(r.id)} onChange={() => setRuns(flip(chosenRuns(), r.id))} label={r.id} /></div>
                </div>)}</For>
            </Show>

            <div class="set-cap">{ta('include')}</div>
            <For each={SECTION_IDS}>{(id) => (
              <div class="set-row adv-row-click" onClick={() => setSecs(flip(secs(), id))}>
                <div class="set-row-text"><div class="set-row-title">{ta('sec_' + id)}</div></div>
                <div class="set-row-ctl"><Toggle checked={secs().includes(id)} onChange={() => setSecs(flip(secs(), id))} label={ta('sec_' + id)} /></div>
              </div>)}</For>

            <div class="set-cap">{ta('note_lbl')}</div>
            <textarea class="adv-textarea" maxLength={1000} value={note()} onInput={(e) => setNote(e.currentTarget.value)} />
            <Show when={err()}><div class="adv-err u-mt8">{err()}</div></Show>
          </div>
          <div class="adv-sheet-foot">
            <button class="btn btn-glass" onClick={close}>{ta('cancel')}</button>
            <button class="btn btn-primary" disabled={busy() || !secs().length} onClick={go}>{busy() ? '…' : ta('create')}</button>
          </div>
        </div>
      </div>
    </Portal>
  )
}

function Reports() {
  const [list, setList] = createSignal(null)
  const [open, setOpen] = createSignal(null)
  const [rep, setRep] = createSignal(null)
  const [note, setNote] = createSignal('')
  const load = async () => { const r = await get('/reports'); setList(r); if (!open() && r.items[0]) show(r.items[0].id) }
  const show = async (id) => { setOpen(id); setRep(null); try { setRep(await get('/reports/' + id)) } catch (e) { setNote(errMsg(e)) } }
  onMount(load)
  const flash = (s) => { setNote(s); setTimeout(() => setNote(''), 2500) }
  const download = async () => { const r = rep(); const res = await saveTextFile(`andromeda-diagnostico-${r.id}.md`, r.markdown, 'text/markdown;charset=utf-8'); flash(res?.ok === false ? ta('report_error') : ta('report_saved')) }
  const copy = async () => { try { await navigator.clipboard.writeText(rep().markdown); flash(ta('copied')) } catch { flash(ta('error')) } }
  const del = async () => { await axios.delete(`${B}/reports/${open()}`); setOpen(null); setRep(null); await load() }
  return (
    <>
      <Show when={advNewReport() && list()}><NewReport runs={list().runs} onClose={() => setAdvNewReport(false)} onCreated={async (id) => { await load(); show(id) }} /></Show>
      <div class="adv-reports">
        <div class="card adv-card">
          <div class="adv-row u-mb8"><h4 class="u-m0">{ta('s_reports')}</h4><button class="btn btn-glass btn-xs" onClick={() => setAdvNewReport(true)}>{ta('new_report')}</button></div>
          <Show when={list()?.items.length} fallback={<div class="adv-muted">{list() ? ta('no_reports') : '…'}</div>}>
            <ul class="adv-list"><For each={list().items}>{(r) => (
              <li class="adv-hist" classList={{ on: open() === r.id }} onClick={() => show(r.id)}>
                <span>{when(r.created)}<div class="adv-muted">{ta('n_sections', { n: r.sections.length })} · {ta('open_f', { n: r.open_findings })}</div></span>
              </li>)}</For></ul>
          </Show>
        </div>
        <div class="card adv-card">
          <Show when={rep()} fallback={<div class="adv-muted">{open() ? '…' : ''}</div>}>
            <div class="adv-row u-mb10">
              <span class="adv-muted">{rep().id}</span>
              <div class="adv-actions u-m0"><Show when={note()}><span class="adv-muted">{note()}</span></Show>
                <button class="btn btn-glass btn-xs" onClick={copy}>{ta('copy')}</button><button class="btn btn-glass btn-xs" onClick={download}>{ta('download')}</button>
                <button class="btn btn-ghost btn-xs" onClick={del}>{ta('delete')}</button></div>
            </div>
            <div class="adv-md preview-md" innerHTML={renderMarkdown(rep().markdown)} />
          </Show>
        </div>
      </div>
    </>
  )
}

// ── Hallazgos ───────────────────────────────────────────────────────────────────────────────────────────────────────────
function Findings() {
  const [items, setItems] = createSignal(null)
  const [err, setErr] = createSignal('')
  const load = async () => { try { setItems((await get('/findings')).items); setErr('') } catch (e) { setErr(errMsg(e)) } }
  onMount(load)
  const setState = async (id, state) => {
    setItems((xs) => xs.map((x) => (x.id === id ? { ...x, state } : x)))
    try { await post(`/findings/${id}/state`, { state }) } catch (e) { setErr(errMsg(e)); load() }
  }
  const openF = () => (items() || []).filter((x) => !['DESCARTADO', 'RESUELTO'].includes(x.state))
  const closedF = () => (items() || []).filter((x) => ['DESCARTADO', 'RESUELTO'].includes(x.state))
  const Card = (p) => (
    <div class="card adv-finding">
      <div class="adv-row"><span class={'adv-sev ' + p.f.severity}>{ta('sev_' + p.f.severity)}</span><span class="adv-muted">{ta('st_' + p.f.state)}</span></div>
      <h5>{p.f.title}</h5>
      <dl class="adv-kv"><dt>{ta('evidence')}</dt><dd>{p.f.evidence || '—'}</dd><dt>{ta('proposal')}</dt><dd>{p.f.proposal || '—'}</dd><dt>{ta('source')}</dt><dd>{p.f.source}</dd></dl>
      <div class="adv-actions">
        <Show when={!p.closed} fallback={<button class="btn btn-ghost btn-xs" onClick={() => setState(p.f.id, 'NUEVO')}>{ta('reopen')}</button>}>
          <Show when={p.f.state !== 'CONFIRMADO'}><button class="btn btn-glass btn-xs" onClick={() => setState(p.f.id, 'CONFIRMADO')}>{ta('confirm')}</button></Show>
          <button class="btn btn-glass btn-xs" onClick={() => setState(p.f.id, 'RESUELTO')}>{ta('resolved')}</button>
          <button class="btn btn-ghost btn-xs" onClick={() => setState(p.f.id, 'DESCARTADO')}>{ta('discard')}</button>
        </Show>
      </div>
    </div>
  )
  return (
    <>
      <Show when={err()}><div class="adv-err">{err()}</div></Show>
      <Show when={items()} fallback={<div class="adv-muted">…</div>}>
        <Show when={openF().length} fallback={<div class="card adv-card adv-muted">{ta('no_findings')}</div>}>
          <For each={openF()}>{(f) => <Card f={f} />}</For>
        </Show>
        <Show when={closedF().length}>
          <details class="u-mt14"><summary class="adv-muted" style="cursor:pointer">{ta('closed', { n: closedF().length })}</summary><div class="disclosure-grid"><div>
            <div class="u-mt10"><For each={closedF()}>{(f) => <Card f={f} closed />}</For></div></div></div></details>
        </Show>
      </Show>
    </>
  )
}

export default function AdvancedDiagnostics() {
  const newReport = () => { setAdvSection('reports'); setAdvNewReport(true) }
  return (
    <div class="panel-page u-pt14">
      <div class="adv-head">
        <div><h3 class="section-title">{ta('title')}</h3><p class="section-sub u-mb0">{ta('subtitle')}</p></div>
        <button class="btn btn-primary" onClick={newReport}>{ta('report')}</button>
      </div>
      <div class="u-mb16">
        <Seg label={ta('title')} value={advSection()} onChange={setAdvSection}
          items={[['status', ta('s_status')], ['usage', ta('s_usage')], ['tests', ta('s_tests')], ['findings', ta('s_findings')], ['reports', ta('s_reports')]]} />
      </div>
      <div class="adv-sec">
        <Show when={advSection() === 'status'}><Status go={setAdvSection} /></Show>
        <Show when={advSection() === 'usage'}><Usage /></Show>
        <Show when={advSection() === 'tests'}><Tests /></Show>
        <Show when={advSection() === 'findings'}><Findings /></Show>
        <Show when={advSection() === 'reports'}><Reports /></Show>
      </div>
    </div>
  )
}
