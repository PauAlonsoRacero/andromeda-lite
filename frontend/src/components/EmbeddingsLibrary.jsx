import ModelSheet from './ModelSheet.jsx'
/**
 * EmbeddingsLibrary.jsx — «Embeddings» dentro de la biblioteca de modelos.
 * Misma estructura que la biblioteca de IAs (intro · chip de estado · buscador · filtros · tarjetas · progreso de descarga),
 * adaptada a lo que importa en un embedding: dimensiones, contexto, idiomas, calidad/velocidad, licencia, prefijos y reindexado.
 * Los embeddings NO son LLM: no cuentan para el límite de «una IA a la vez» de Lite.
 */
import { createSignal, onMount, onCleanup, For, Show } from 'solid-js'
import { startPull, waitPull, pullOf, pulls, speedText } from '../stores/pulls.js'
import axios from 'axios'
import { t } from '../stores/i18n.js'

const Meter = (p) => (
  <span class="emb-meter" title={`${p.value}/5`} aria-label={`${p.value}/5`}>
    <For each={[1, 2, 3, 4, 5]}>{(i) => <i classList={{ on: i <= p.value }} />}</For>
  </span>
)
const fmt = (s, o) => Object.entries(o).reduce((a, [k, v]) => a.replace(`{${k}}`, v), s)

export default function EmbeddingsLibrary() {
  const [rows, setRows] = createSignal([])
  const [info, setInfo] = createSignal({})
  const [st, setSt] = createSignal(null)                 // estado del reindexado
  const [loading, setLoading] = createSignal(true)
  const [online, setOnline] = createSignal(true)
  const [busy, setBusy] = createSignal({})
  const prog = () => Object.fromEntries(Object.entries(pulls()).map(([m, j]) => [m, { ...j, status: speedText(j) || t('emb.downloading') }]))   // MOD-01
  const [errs, setErrs] = createSignal({})
  const [okMsg, setOkMsg] = createSignal('')
  const [copied, setCopied] = createSignal('')
  const [query, setQuery] = createSignal('')
  const [fInst, setFInst] = createSignal(false)
  const [fMulti, setFMulti] = createSignal(false)
  const [fLight, setFLight] = createSignal(false)
  const [free, setFree] = createSignal(null)
  let statusTimer

  const filtered = () => rows().filter(m => {
    const q = query().trim().toLowerCase()
    if (q && !`${m.id} ${m.note} ${m.langs}`.toLowerCase().includes(q)) return false
    if (fInst() && !m.installed) return false
    if (fMulti() && !/100|multi|~100|es,/i.test(m.langs)) return false
    if (fLight() && m.gb > 1) return false
    return true
  })
  const fit = (m) => (free() == null ? null : (m.gb * 1.4 <= free() ? 'ok' : 'tight'))

  async function load() {
    try {
      const r = await axios.get('/api/models/embeddings')
      setRows(r.data.models || []); setInfo({ active: r.data.active, chosen: r.data.chosen }); setSt(r.data.status || null); setOnline(r.data.ollama_online !== false)
    } catch (e) { setErrs(x => ({ ...x, _: e?.response?.data?.error || String(e?.message || e) })) }
    setLoading(false)
  }
  async function poll() {
    try { setSt((await axios.get('/api/models/embeddings/status')).data.status || null) } catch { /* sin backend */ }
  }
  onMount(async () => {
    load()
    try { setFree((await axios.get('/api/health/vram-plan')).data?.vram_free_gb ?? null) } catch { /* sin GPU detectada */ }
    statusTimer = setInterval(poll, 2500)
  })
  onCleanup(() => { clearInterval(statusTimer) })

  const setErr = (id, v) => setErrs(e => ({ ...e, [id]: v }))
  async function install(id) {
    setBusy(b => ({ ...b, [id]: 'pull' })); setErr(id, '')
    try {
      await startPull(id)                                   // MOD-01: almacén global, sin sondeo propio
      const fin = await waitPull(id)
      if (fin !== 'done') setErr(id, t(pullOf(id)?.error_key || (fin === 'cancelled' ? 'mex.dl_cancelled' : 'mex.dl_fail')))
      setBusy(b => ({ ...b, [id]: undefined })); load()
    } catch (e) { setBusy(b => ({ ...b, [id]: undefined })); setErr(id, t(e?.key || e?.response?.data?.error_key || 'mex.dl_fail')) }
  }
  async function use(id) {
    setBusy(b => ({ ...b, [id]: 'use' })); setErr(id, ''); setOkMsg('')
    try { await axios.put('/api/models/embeddings/active', { model: id }); setOkMsg(t('emb.reindex')) }
    catch (e) { const d = e?.response?.data; setErr(id, d ? `${d.error}${d.hint ? ` — ${d.hint}` : ''}` : String(e?.message || e)) }
    setBusy(b => ({ ...b, [id]: undefined })); load(); poll()
  }
  async function auto() {
    setOkMsg('')
    try { await axios.put('/api/models/embeddings/active', { model: null }); setOkMsg(t('emb.reindex')) } catch (e) { setErr('_', String(e?.message || e)) }
    load(); poll()
  }
  async function copy(cmd) {
    try { await navigator.clipboard.writeText(cmd); setCopied(cmd); setTimeout(() => setCopied(''), 1500) } catch { /* sin portapapeles */ }
  }
  const pct = () => { const s = st(); return s && s.facts ? Math.round((s.indexed / s.facts) * 100) : 100 }
  const anyFilter = () => query() || fInst() || fMulti() || fLight()
  const chip = (on) => `emb-fchip${on ? ' on' : ''}`

  return (
    <div class="emb-lib">
      <div class="emb-intro">{t('emb.intro')}</div>

      {/* Estado del índice: modelo en uso, dimensión y avance del reindexado */}
      <div class="emb-status anim-spring">
        <div class="emb-status-top">
          <span class="emb-dot" classList={{ ok: online() && !st()?.error, bad: !online() || !!st()?.error }} />
          <span class="emb-status-model"><b>{st()?.model || info().active || '—'}</b>
            <Show when={st()?.dim}><span> · {st().dim} d</span></Show>
            <span class="emb-status-mode"> · {info().chosen ? t('emb.in_use') : t('emb.auto')}</span></span>
          <Show when={info().chosen}><button class="emb-link" onClick={auto}>{t('emb.back_auto')}</button></Show>
        </div>
        <Show when={st() && st().facts > 0}>
          <div class="emb-bar" classList={{ run: st().running }}><div style={`width:${pct()}%`} /></div>
          <div class="emb-status-sub">
            <Show when={st().running} fallback={st().pending > 0
              ? fmt(t('emb.idx_wait'), { n: st().pending })
              : fmt(t('emb.idx_ok'), { a: st().indexed, b: st().facts })}>
              {fmt(t('emb.idx_running'), { a: st().done, b: st().batch_total })}
            </Show>
          </div>
        </Show>
        <Show when={st()?.error}><div class="emb-status-err">⚠ {st().error}</div></Show>
        <Show when={!online()}><div class="emb-status-err">⚠ {t('emb.offline')}</div></Show>
      </div>
      <Show when={okMsg()}><div class="ios-note ios-note-ok" style="margin-bottom:12px">✓ {okMsg()}</div></Show>
      <Show when={errs()._}><div class="ios-note ios-note-err" style="margin-bottom:12px">{errs()._}</div></Show>

      <div class="ios-search" style="margin-bottom:12px">
        <span style="color:var(--text-3);font-size:var(--fs-md)">⌕</span>
        <input aria-label={t('emb.search')} placeholder={t('emb.search')} value={query()} onInput={e => setQuery(e.target.value)} />
      </div>
      <div class="emb-filters">
        <button class={chip(fInst())} onClick={() => setFInst(!fInst())}>{t('emb.f_installed')}</button>
        <button class={chip(fMulti())} onClick={() => setFMulti(!fMulti())}>{t('emb.f_multi')}</button>
        <button class={chip(fLight())} onClick={() => setFLight(!fLight())}>{t('emb.f_light')}</button>
        <Show when={anyFilter()}><button class="emb-link" onClick={() => { setQuery(''); setFInst(false); setFMulti(false); setFLight(false) }}>{t('emb.clear')}</button></Show>
        <button class="emb-link" style="margin-left:auto" onClick={load} disabled={loading()}>↺ {t('common.refresh')}</button>
      </div>

      <Show when={!loading()} fallback={<div style="text-align:center;padding:40px;color:var(--text-3)">{t('mex.loading')}</div>}>
        <Show when={filtered().length} fallback={<div style="text-align:center;padding:40px;color:var(--text-3)">{t('emb.no_match')}</div>}>
          <div class="stagger" style="display:flex;flex-direction:column;gap:14px">
            <For each={filtered()}>{(m) => (
              <div class="ios-model-card lift" classList={{ 'emb-active': m.active }}>
                <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px">
                  <div style="flex:1;min-width:0">
                    <div style="display:flex;align-items:center;gap:9px;flex-wrap:wrap">
                      <ModelSheet item={m} items={rows()} embedding />
                      <Show when={m.recommended}><span class="ios-tier-badge" style="color:var(--green);border-color:var(--green)33">★ {t('emb.recommended')}</span></Show>
                      <Show when={m.active}><span class="ios-tier-badge" style="color:var(--purple);border-color:var(--purple)33">● {t('emb.in_use')}</span></Show>
                      <Show when={m.installed && !m.active}><span class="ios-tier-badge" style="color:var(--blue);border-color:var(--blue)33">✓ {t('emb.installed')}</span></Show>
                    </div>
                    <div style="font-size:var(--fs-sm);color:var(--text-3);margin-top:4px">{m.params} · {m.license}</div>
                  </div>
                  <Show when={fit(m)}>
                    <div class="ios-fit-pill" style={fit(m) === 'ok' ? 'background:rgba(52,211,153,0.14);color:var(--green)' : 'background:rgba(240,164,140,0.16);color:var(--pink)'}>
                      <span>✓</span>{fit(m) === 'ok' ? t('emb.fit_ok') : t('emb.fit_tight')}
                    </div>
                  </Show>
                </div>

                <div style="font-size:var(--fs-base);color:var(--text-2);line-height:1.55;margin:12px 0">{m.note}</div>

                <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px">
                  <div class="ios-metric"><span class="ios-metric-label">{t('emb.col_disk')}</span><span class="ios-metric-value">{m.gb} GB</span></div>
                  <div class="ios-metric"><span class="ios-metric-label">{t('emb.col_dim')}</span><span class="ios-metric-value">{m.dim}</span></div>
                  <div class="ios-metric"><span class="ios-metric-label">{t('emb.col_ctx')}</span><span class="ios-metric-value">{m.ctx >= 1024 ? `${Math.round(m.ctx / 1024)}k` : m.ctx}</span></div>
                  <div class="ios-metric"><span class="ios-metric-label">{t('emb.col_langs')}</span><span class="ios-metric-value">{m.langs}</span></div>
                </div>
                <div class="emb-meters">
                  <span>{t('emb.col_quality')} <Meter value={m.quality} /></span>
                  <span>{t('emb.col_speed')} <Meter value={m.speed} /></span>
                  <Show when={m.prefixes}><span class="ios-tag" title={t('emb.uses_prefix')}>{t('emb.uses_prefix')}</span></Show>
                </div>

                <code class="emb-cmd">{m.pull}</code>
                <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
                  <Show when={!m.installed}>
                    <button class="btn btn-primary" style="font-size:var(--fs-base);padding:9px 18px" disabled={!!busy()[m.id]} onClick={() => install(m.id)}>
                      {busy()[m.id] === 'pull' ? t('mex.downloading') : t('emb.install')}
                    </button>
                  </Show>
                  <Show when={m.installed && !m.active}>
                    <button class="btn btn-primary" style="font-size:var(--fs-base);padding:9px 18px" disabled={!!busy()[m.id]} onClick={() => use(m.id)}>
                      {busy()[m.id] === 'use' ? '…' : t('emb.use')}
                    </button>
                  </Show>
                  <button class="btn btn-glass" style="font-size:var(--fs-base);padding:9px 16px" onClick={() => copy(m.pull)}>
                    {copied() === m.pull ? '✓ ' + t('emb.copied') : t('emb.copy')}
                  </button>
                </div>

                <Show when={busy()[m.id] === 'pull'}>
                  <div class="dl-progress anim-slide">
                    <div class="dl-progress-head">
                      <span class="dl-progress-status">{prog()[m.id]?.status || t('emb.downloading')}</span>
                      <span class="dl-progress-nums">{(prog()[m.id]?.pct || 0).toFixed(0)}%</span>
                    </div>
                    <div class="dl-progress-track"><div class="dl-progress-fill" style={`width:${Math.max(2, prog()[m.id]?.pct || 0)}%`} /></div>
                  </div>
                </Show>
                <Show when={errs()[m.id]}><div class="ios-note ios-note-err">{errs()[m.id]}</div></Show>
              </div>
            )}</For>
          </div>
        </Show>
      </Show>
      <p class="mx-note" style="margin-top:12px">{t('emb.footnote')}</p>
    </div>
  )
}
