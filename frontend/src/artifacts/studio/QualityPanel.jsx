/**
 * QualityPanel.jsx — cómo ha quedado: nota medida, qué corregir en cada sección, antes y después, y cómo lo ve alguien con daltonismo o en grises.
 * La nota sale de medir (contraste, textos cortados o encimados, fórmulas rotas…), no de una opinión. «Corregir» pide a Andromeda que lo arregle:
 * vuelve a medir y solo guarda si mejora. props: a, vision(), setVision(k), close()
 */
import { createEffect, createSignal, For, on, onCleanup, Show } from 'solid-js'
import { t, lang } from '../../stores/i18n.js'
import { forcedModel } from '../../stores/activeModel.js'
import { envPrivate } from '../../stores/artifactCreate.js'
import { emitRevision } from '../shared/artcollab.js'
import { ta } from '../shared/art2Text.js'
import { IconBtn } from '../shared/parts.jsx'
import { call, at, viewUrl, tone, problems, improve, VISIONS } from './studio.js'
import './studio.css'

const nf = (x) => Number(x).toLocaleString(lang(), { minimumFractionDigits: 1, maximumFractionDigits: 1 })

/** Dos revisiones de la misma sección, una encima de otra: el control descubre la de antes. Las zonas que cambian van recuadradas. */
function Compare(p) {
  const [cut, setCut] = createSignal(50)
  const [d, setD] = createSignal(null)
  createEffect(on(() => [p.a.id, p.a.revision, p.base, p.section], ([id, rev, base, section]) => {
    let alive = true
    onCleanup(() => { alive = false })
    setD(null)
    call(`${at(id, '/diff')}?${new URLSearchParams({ base, rev, ...(section ? { section } : {}) })}`).then((r) => alive && setD(r)).catch(() => alive && setD({ boxes: [], failed: true }))
  }))
  const size = () => d()?.size || [1, 1]
  return (
    <figure class="qa-cmp">
      <div class="qa-cmp-v" style={{ '--cut': `${cut()}%` }}>
        <img src={viewUrl(p.a.id, p.section, p.a.revision, 960)} alt={ta('st.qa_after')} />
        <Show when={!d()?.new}><img class="old" src={viewUrl(p.a.id, p.section, p.base, 960)} alt={ta('st.qa_before')} /></Show>
        <For each={d()?.boxes || []}>{(b) => <i style={{ left: `${100 * b.x / size()[0]}%`, top: `${100 * b.y / size()[1]}%`, width: `${100 * b.w / size()[0]}%`, height: `${100 * b.h / size()[1]}%` }} />}</For>
      </div>
      <input type="range" min="0" max="100" value={cut()} aria-label={`${ta('st.qa_before')} / ${ta('st.qa_after')}`} onInput={(e) => setCut(+e.currentTarget.value)} />
      <figcaption><span>{ta('st.qa_before')}</span><span>{d()?.new ? ta('st.qa_new') : d() && !d().boxes.length && !d().failed ? ta('st.qa_same') : ''}</span><span>{ta('st.qa_after')}</span></figcaption>
    </figure>
  )
}

export default function QualityPanel(p) {
  const [res, setRes] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [run, setRun] = createSignal(null)               // último evento de la corrección en marcha
  const [end, setEnd] = createSignal(null)
  const [base, setBase] = createSignal(null)             // revisión con la que se compara
  const [section, setSection] = createSignal('')
  let ctl, timer
  onCleanup(() => { ctl?.abort(); clearTimeout(timer) })
  const measure = async (id, rev) => {
    try { const r = await call(at(id, '/check')); if (p.a.id === id && r.revision >= rev) { setRes(r); setErr('') } } catch (e) { if (p.a.id === id) setErr(String(e.message || e)) }
  }
  // Se mide al abrir y cada vez que cambia la revisión, cuando la persona deja de escribir un momento.
  createEffect(on(() => [p.a.id, p.a.revision], ([id, rev], prev) => {
    if (prev && prev[0] !== id) { setRes(null); setBase(null); setEnd(null); setSection('') }
    clearTimeout(timer)
    timer = setTimeout(() => measure(id, rev), prev && prev[0] === id ? 700 : 0)
  }))
  const list = () => problems(res())
  const what = (f) => { const k = `st.r_${f.rule}`, s = ta(k); return lang() === 'es' || s === k ? f.message : s }
  const fix = async () => {
    if (ctl) { ctl.abort(); return }
    ctl = new AbortController()
    const id = p.a.id
    setEnd(null); setErr(''); setRun({ type: 'check' })
    try {
      const last = await improve(id, { model: forcedModel() || '', vision: true }, { signal: ctl.signal, onEvent: setRun })
      if (last.type === 'error') setErr([ta('st.qa_err'), last.detail].filter(Boolean).join(' '))
      else {
        setEnd(last)
        if (last.changed) {
          const r = await fetch(`/api/art/${encodeURIComponent(id)}`).then((x) => x.json())
          emitRevision(r, 'agent'); setBase(last.base)
        }
      }
    } catch (e) { if (e.name !== 'AbortError') setErr(String(e.message || e)) } finally { ctl = null; setRun(null) }
  }
  const status = () => { const r = run(); return r?.type === 'fixing' ? ta('st.qa_fixing', { n: r.round }) : r?.type === 'critique' ? ta('st.qa_looking') : r?.type === 'saved' ? ta('st.qa_saved', { score: nf(r.score) }) : ta('st.qa_measuring') }
  const pick = (id) => { setSection(id); if (base() == null && p.a.revision > 1) setBase(p.a.revision - 1) }
  return (
    <aside class="st-side qa" aria-label={ta('st.qa')} data-testid="quality-panel" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); p.close() } }}>
      <header><h3>{ta('st.qa')}</h3><IconBtn icon="close" label={t('uic.close')} onClick={p.close} /></header>
      <div class="st-body">
        <Show when={res()} fallback={<Show when={!err()}><p class="ax-progress"><span class="ax-pulse" aria-hidden="true" />{ta('st.qa_measuring')}</p></Show>}>
          <div class="qa-score" data-tone={res().ok ? 'ok' : tone(res().score, res().pass)}>
            <svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="32" cy="32" r="28" /><circle cx="32" cy="32" r="28" pathLength="10" stroke-dasharray={`${res().score} 10`} /></svg>
            <b data-testid="quality-score">{nf(res().score)}</b>
            <span>{ta(list().length ? 'st.qa_some' : 'st.qa_none', { n: list().reduce((n, s) => n + s.findings.length, 0) })}</span>
          </div>
        </Show>
        <Show when={err()}><p class="ax-note warn" role="alert">{err()}</p></Show>
        <Show when={run()}><p class="ax-progress" role="status"><span class="ax-pulse" aria-hidden="true" />{status()}</p></Show>
        <Show when={end()}><p class="ax-note" role="status">{end().changed ? ta('st.qa_done', { a: nf(end().before), b: nf(end().after) }) : ta('st.qa_kept')}</p></Show>
        <Show when={list().length || run()}><button type="button" class="ax-btn" classList={{ main: !run() }} disabled={envPrivate()} onClick={fix} data-testid="quality-fix">{ta(run() ? 'art2.cancel' : 'st.qa_fix')}</button></Show>
        <Show when={list().length}>
          <ul class="qa-list">
            <For each={list()}>{(s) => (
              <li><button type="button" class="st-row" aria-pressed={section() === s.id} disabled={!res().image} onClick={() => pick(s.id)}><span>{s.title || s.id}</span><small>{nf(s.score)}</small></button>
                <ul><For each={s.findings}>{(f) => <li data-sev={f.severity}>{what(f)}</li>}</For></ul></li>
            )}</For>
          </ul>
        </Show>
        <Show when={res()?.image && p.a.revision > 1}>
          <h4>{ta('st.qa_compare')}</h4>
          <Show when={base() != null && base() < p.a.revision} fallback={<button type="button" class="ax-btn" onClick={() => setBase(p.a.revision - 1)}>{ta('st.qa_compare_show')}</button>}>
            <Show when={res().sections.length > 1}><select class="st-in" aria-label={ta('st.qa_section')} value={section() || res().sections[0].id} onChange={(e) => setSection(e.currentTarget.value)}>
              <For each={res().sections}>{(s, i) => <option value={s.id}>{s.title || `${i() + 1}`}</option>}</For></select></Show>
            <Compare a={p.a} base={base()} section={section() || res().sections[0]?.id} />
          </Show>
        </Show>
        <h4>{ta('st.qa_vision')}</h4>
        <div class="qa-vis" role="radiogroup" aria-label={ta('st.qa_vision')}>
          <For each={['', ...VISIONS]}>{(k) => <button type="button" role="radio" aria-checked={p.vision() === k} onClick={() => p.setVision(k)} data-vision={k || 'normal'}>{ta(`st.v_${k || 'normal'}`)}</button>}</For>
        </div>
      </div>
    </aside>
  )
}
