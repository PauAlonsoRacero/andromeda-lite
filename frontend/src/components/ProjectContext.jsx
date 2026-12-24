/**
 * ProjectContext.jsx — PMN-009: editor de instrucciones con plantilla, revisión y diff, e inspector «Qué recibirá la próxima tarea».
 * Todo es de SOLO LECTURA (POST /api/projects/{id}/instructions/analyze y /context-preview): no guarda, no activa reglas y no
 * concede nada. El texto de instrucciones es una directriz; restringir de verdad se hace con una regla de política, aparte.
 * props: pid, text() (instrucciones en edición), setText(v), revision() (revisión que vio el navegador).
 */
import { createSignal, For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { ScopeToggle } from './MemoryScope.jsx'
import { applyTemplate, contextRows, contextWarnings, contextTokens, analysisSummary } from '../services/projectview.js'

async function call(u, body) {
  try {
    const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    return { ok: r.ok, d: await r.json().catch(() => ({})) }
  } catch { return { ok: false, d: {} } }
}

export default function ProjectContext(p) {
  const [mode, setMode] = createSignal('chat')
  const [pv, setPv] = createSignal(null)
  const [an, setAn] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const base = () => `/api/projects/${encodeURIComponent(p.pid)}`
  const analyze = async () => {
    setBusy(true); setErr('')
    const { ok, d } = await call(`${base()}/instructions/analyze`, { instructions: p.text(), revision: p.revision?.() || 1 })
    if (ok) setAn(d); else { setAn(null); setErr(d?.error_key ? t(d.error_key) : t('p5.error')) }
    setBusy(false)
  }
  const preview = async () => {
    setBusy(true); setErr('')
    // client_instructions: lo que este navegador enviaría hoy; si el backend tiene otra versión se avisa (instrucciones viejas)
    const { ok, d } = await call(`${base()}/context-preview`, { mode: mode(), client_instructions: p.text() })
    if (ok) setPv(d); else { setPv(null); setErr(d?.error_key ? t(d.error_key) : t('p5.error')) }
    setBusy(false)
  }
  const sum = () => analysisSummary(an())
  const rows = () => contextRows(pv())
  return (
    <div class="pmn-ctx" data-testid="project-context">
      <div class="pj-btns">
        <button class="mac-btn" onClick={() => p.setText(applyTemplate(p.text()))} disabled={!!(p.text() || '').trim()}>{t('pmn.template')}</button>
        <button class="mac-btn" disabled={busy()} onClick={analyze}>{t('pmn.review')}</button>
      </div>
      <Show when={err()}><div class="pj-err" role="alert">{err()}</div></Show>
      <Show when={an()}>
        <Show when={sum().conflict}><div class="pj-err" role="alert">{t('pmn.rev_conflict')}</div></Show>
        <Show when={sum().overLimit}><div class="pj-err" role="alert">{t('pmn.over_limit')}</div></Show>
        <div class="pj-hint">{t('pmn.an_summary').replace('{c}', String(sum().critical)).replace('{k}', String(sum().conflicts)).replace('{g}', String(sum().grants))}</div>
        <Show when={an().diff}><pre class="pj-diff" tabindex="0" aria-label={t('pmn.diff')}>{an().diff}</pre></Show>
        <Show when={sum().suggested.length}>
          <div class="pj-hint">{t('pmn.suggest')}</div>
          <div class="pj-files"><For each={sum().suggested}>{(s) => <div class="pj-file"><span class="pj-file-n">{s.text}</span><span class="pj-sub">{s.translation}</span></div>}</For></div>
        </Show>
      </Show>
      <ScopeToggle pid={p.pid} />
      <div class="pj-hint">{t('pmn.ctx_hint')}</div>
      <div class="pj-btns">
        <select class="g-input" aria-label={t('pmn.mode')} value={mode()} onChange={(e) => setMode(e.currentTarget.value)}>
          <option value="chat">{t('pmn.mode_chat')}</option>
          <option value="agent">{t('pmn.mode_agent')}</option>
        </select>
        <button class="mac-btn primary" disabled={busy()} onClick={preview}>{t('pmn.ctx_run')}</button>
      </div>
      <Show when={pv()}>
        <For each={contextWarnings(pv())}>{(w) => <div class={w.level === 'critical' ? 'pj-err' : 'pj-hint'} role={w.level === 'critical' ? 'alert' : 'status'}>{t(w.key)}</div>}</For>
        <div class="pj-hint">{t('pmn.tokens').replace('{n}', String(contextTokens(pv())))}</div>
        <div class="pj-files">
          <For each={rows()}>{(r) => (
            <div class="pj-file" data-status={r.status}>
              <span class="pj-file-n">{r.layerKey ? t(r.layerKey) : r.layer} · {r.source}</span>
              <span class="pj-sub">{t(`pmn.st_${r.status}`)}{r.reasonKey ? ` — ${t(r.reasonKey)}` : ''} · {r.tokens} tok</span>
            </div>
          )}</For>
        </div>
        <Show when={pv().live?.stale}><div class="pj-hint">{t('pmn.live_stale')}</div></Show>
      </Show>
    </div>
  )
}
