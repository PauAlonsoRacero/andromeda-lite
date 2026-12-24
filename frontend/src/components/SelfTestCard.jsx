/**
 * SelfTestCard.jsx — botón «Prueba» del panel de diagnóstico.
 * Lanza el recorrido automático de toda la app (backend), muestra el avance en vivo y ofrece el informe (.md / .json)
 * para mandárselo a Claude. Nada de esto toca tus datos: lo que escribe lleva una marca y se borra al terminar.
 */
import { createSignal, onCleanup, onMount, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'

const ICON = { ok: '✔', warn: '⚠', fail: '✖', skip: '⏭' }
const COLOR = { ok: 'var(--green)', warn: 'var(--amber)', fail: 'var(--red)', skip: 'var(--text-3)' }
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

export default function SelfTestCard() {
  const [passes, setPasses] = createSignal(2)
  const [scope, setScope] = createSignal('completa')
  const [v, setV] = createSignal({ status: 'idle' })
  const [rows, setRows] = createSignal([])
  const [err, setErr] = createSignal('')
  const [copied, setCopied] = createSignal(false)
  const [saving, setSaving] = createSignal(false)
  const [savedAt, setSavedAt] = createSignal([])
  let timer, next = 0

  const running = () => v().status === 'starting' || v().status === 'running'
  const finished = () => ['done', 'cancelled', 'error'].includes(v().status)
  const pct = () => {
    const x = v(); if (!x.total_est) return 0
    return finished() ? 100 : Math.min(97, Math.round((x.done / x.total_est) * 100))
  }

  async function poll() {
    try {
      const d = (await axios.get('/api/diagnostics/selftest', { params: { since: next } })).data
      if (d.status === 'idle') { setV(d); stop(); return }
      next = d.next ?? next
      setRows(r => [...r, ...(d.results || [])].slice(-400))
      setV(d)
      if (!['starting', 'running'].includes(d.status)) stop()
    } catch { /* backend ocupado: se reintenta */ }
  }
  const go = () => { stop(); timer = setInterval(poll, 1000) }
  const stop = () => { clearInterval(timer); timer = null }
  onMount(async () => { await poll(); if (running()) go() })
  onCleanup(stop)

  async function start() {
    setErr(''); setRows([]); next = 0
    try {
      const d = (await axios.post('/api/diagnostics/selftest', { passes: passes(), scope: scope() })).data
      setV(d); go()
    } catch (e) { setErr(e?.response?.data?.error || String(e?.message || e)) }
  }
  async function cancel() { try { await axios.delete('/api/diagnostics/selftest') } catch { /* ya terminó */ } poll() }
  async function copy() {
    try {
      const txt = (await axios.get('/api/diagnostics/selftest/report', { params: { fmt: 'md' }, responseType: 'text', transformResponse: x => x })).data
      await navigator.clipboard.writeText(txt); setCopied(true); setTimeout(() => setCopied(false), 1800)
    } catch (e) { setErr(String(e?.message || e)) }
  }
  // Guarda en la carpeta Descargas desde el backend: en escritorio un <a download> navega a la página y deja atrapado al usuario.
  async function save(fmt) {
    setSaving(true); setErr('')
    try {
      const d = (await axios.post('/api/diagnostics/selftest/save', { fmt, reveal: true })).data
      setSavedAt(d.paths || [])
    } catch (e) { setErr(e?.response?.data?.error || String(e?.message || e)) }
    setSaving(false)
  }
  const seg = (on) => `emb-fchip${on ? ' on' : ''}`

  return (
    <div class="card st-card" style="padding:16px;margin-top:14px">
      <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:14px;flex-wrap:wrap">
        <div style="min-width:240px;flex:1">
          <div style="font-size:var(--fs-base);font-weight:700">{t('st.title')}</div>
          <div style="font-size:var(--fs-sm);color:var(--text-3);line-height:1.5;margin-top:4px">{t('st.desc')}</div>
        </div>
        <Show when={!running()} fallback={<button class="btn" style="background:var(--red);color:#fff" onClick={cancel}>{t('st.cancel')}</button>}>
          <button class="btn btn-primary" onClick={start}>▶ {t('st.btn')}</button>
        </Show>
      </div>

      <Show when={!running()}>
        <div style="display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin-top:12px">
          <span style="display:flex;gap:6px;align-items:center;font-size:var(--fs-xs);color:var(--text-3)">{t('st.passes')}
            <button class={seg(passes() === 1)} aria-label={`${t('st.passes')} 1`} onClick={() => setPasses(1)}>1</button>
            <button class={seg(passes() === 2)} aria-label={`${t('st.passes')} 2`} onClick={() => setPasses(2)}>2</button></span>
          <span style="display:flex;gap:6px;align-items:center;font-size:var(--fs-xs);color:var(--text-3)">{t('st.scope')}
            <button class={seg(scope() === 'rapida')} onClick={() => setScope('rapida')} title={t('st.fast_d')}>{t('st.fast')}</button>
            <button class={seg(scope() === 'completa')} onClick={() => setScope('completa')} title={t('st.full_d')}>{t('st.full')}</button></span>
        </div>
        <div style="font-size:var(--fs-xs);color:var(--text-3);margin-top:8px;line-height:1.5">{scope() === 'completa' ? t('st.full_d') : t('st.fast_d')}</div>
      </Show>

      <Show when={err()}><div class="ios-note ios-note-err" style="margin-top:10px">{err()}</div></Show>

      <Show when={v().status !== 'idle'}>
        <div class="emb-bar" classList={{ run: running() }} style="margin-top:14px"><div style={`width:${pct()}%`} /></div>
        <div style="display:flex;flex-wrap:wrap;gap:6px 14px;font-size:var(--fs-xs);color:var(--text-3);align-items:center">
          <span>{t('st.state_' + v().status)}</span>
          <span>{t('st.pass')} {v().pass || 0}/{v().passes}</span>
          <span>{v().done}/{v().total_est || '…'}</span>
          <span>{fmtTime(v().elapsed_s || 0)}</span>
          <For each={['ok', 'warn', 'fail', 'skip']}>{(k) => <span style={`color:${COLOR[k]};font-weight:600`}>{ICON[k]} {v().counts?.[k] ?? 0}</span>}</For>
        </div>
        <Show when={running() && v().current}><div class="st-current">{v().current}</div></Show>
        <Show when={v().error}><div class="ios-note ios-note-err" style="margin-top:8px">{v().error}</div></Show>

        <div class="st-list">
          <For each={[...rows()].reverse().slice(0, 14)}>{(r) => (
            <div class="st-row" title={r.error || r.detail}>
              <span style={`color:${COLOR[r.status]};width:16px;flex:none`}>{ICON[r.status]}</span>
              <span class="st-name">{r.group} · {r.name}</span>
              <span class="st-ms">{r.ms} ms</span>
            </div>
          )}</For>
        </div>

        <Show when={finished() && v().report?.md}>
          <div class="st-report">
            <div style="font-weight:600;font-size:var(--fs-sm)">{t('st.ready')}</div>
            <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">
              <button class="btn btn-primary" disabled={saving()} onClick={() => save('md')}>⬇ {t('st.dl_md')}</button>
              <button class="btn btn-glass" disabled={saving()} onClick={() => save('json')}>⬇ {t('st.dl_json')}</button>
              <button class="btn btn-glass" onClick={copy}>{copied() ? '✓ ' + t('st.copied') : t('st.copy')}</button>
            </div>
            <Show when={savedAt().length}><div class="ios-note ios-note-ok" style="margin-top:8px;word-break:break-all">✓ {t('st.downloaded')}: {savedAt().join(' · ')}</div></Show>
            <div style="font-size:var(--fs-micro);color:var(--text-3);margin-top:8px;font-family:var(--mono);word-break:break-all">{t('st.saved_in')}: {v().report.md}</div>
            <div style="font-size:var(--fs-xs);color:var(--text-3);margin-top:6px">{t('st.send_hint')}</div>
          </div>
        </Show>
      </Show>
    </div>
  )
}
