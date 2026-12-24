/**
 * BlueprintPanel.jsx — el esquema antes de montarlo: cada sección con su miniatura real, su diseño (un clic) y su sitio (arrastrar o Alt+flechas).
 * Cambiar de diseño conserva el contenido; los diseños que obligarían a inventar algo no se ofrecen. Nada se guarda hasta «Crear».
 * props: a, plan {ask, files}, model(), onDone(artefacto), onClose()
 */
import { createSignal, For, onCleanup, onMount, Show } from 'solid-js'
import { t, lang } from '../../stores/i18n.js'
import { ta } from '../shared/art2Text.js'
import { IconBtn } from '../shared/parts.jsx'
import { call, move, patchSection, removeSection, dropIndex } from './studio.js'
import './studio.css'

/** Dibujo de un diseño: las mismas zonas que usa el montaje (12 columnas), en pequeño. */
const SHAPES = {
  hero: 'M3 8h12v3H3zM3 13h8v1.5H3z', split_50_50: 'M3 3h12v2H3zM3 8h8v8H3zM13 8h8v8h-8z', kpi_3col: 'M3 3h12v2H3zM3 9h5v6H3zM9.5 9h5v6h-5zM16 9h5v6h-5z',
  comparison_table: 'M3 3h12v2H3zM3 8h18v2H3zM3 11.5h18v1H3zM3 14.5h18v1H3z', timeline: 'M3 3h12v2H3zM3 11h18v1H3zM4 9.5h3v4H4zM10.5 9.5h3v4h-3zM17 9.5h3v4h-3z',
  data_story: 'M3 3h12v2H3zM3 12h2.5v4H3zM6.5 9h2.5v7H6.5zM10 7h2.5v9H10zM15 8h6v1.5h-6zM15 11.5h6V13h-6z', quote_full: 'M5 6h14v2H5zM5 10h11v2H5zM5 15h5v1.5H5z',
  cards: 'M3 3h12v2H3zM3 7.5h5v4H3zM9.5 7.5h5v4h-5zM16 7.5h5v4h-5zM3 13h5v4H3zM9.5 13h5v4h-5zM16 13h5v4h-5z', agenda: 'M3 3h6v13H3zM12 4h9v1.5h-9zM12 8h9v1.5h-9zM12 12h9v1.5h-9z',
}
const Shape = (p) => <svg width="24" height="19" viewBox="0 0 24 19" aria-hidden="true"><path d={SHAPES[p.id]} fill="currentColor" /></svg>

export default function BlueprintPanel(p) {
  const [data, setData] = createSignal(null)              // {blueprint, warnings, options, previews}
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal('plan')
  const [style, setStyle] = createSignal({})
  const [drag, setDrag] = createSignal(null)               // {from, over, below}
  const [say, setSay] = createSignal('')
  const ctl = new AbortController()
  onCleanup(() => ctl.abort())
  let list
  const bp = () => data()?.blueprint
  const layouts = (s) => { const o = data().options[s.id] || []; return Object.keys(SHAPES).filter((k) => k === s.layout_id || o.includes(k)) }

  /** Una llamada cada vez; si llega otra, manda la última. */
  let ticket = 0
  const send = async (kind, path, body) => {
    const n = ++ticket
    setBusy(kind); setErr('')
    try {
      const r = await call(path, body, { signal: ctl.signal })
      if (n === ticket) setData(r)
      return r
    } catch (e) { if (e.name !== 'AbortError' && n === ticket) setErr(String(e.message || e)) } finally { if (n === ticket) setBusy('') }
  }
  const plan = () => send('plan', '/blueprint', { env_type: p.a.type, ask: p.plan.ask, files: p.plan.files, lang: lang(), model: p.model?.() || '', source: p.a.content.source || '', sheet: p.a.content.sheet || '', ...style() })
  onMount(plan)
  const check = (next) => { setData({ ...data(), blueprint: next }); return send('check', '/blueprint/check', { blueprint: next, ...style() }) }
  const relayout = (s, id) => s.layout_id !== id && send('check', '/blueprint/relayout', { blueprint: bp(), section: s.id, layout_id: id, ...style() })
  const reorder = (from, to, focus) => {
    const secs = move(bp().sections, from, to)
    if (secs === bp().sections) return
    check({ ...bp(), sections: secs })
    setSay(ta('st.bp_moved', { n: to + 1, total: secs.length }))
    if (focus) queueMicrotask(() => list?.children[to]?.focus())
  }
  const title = (s, v) => { const x = v.trim(); if (x && x !== s.title) check(patchSection(bp(), s.id, { title: x })) }
  const create = async () => {
    setBusy('make'); setErr('')
    try { p.onDone(await call('/assemble', { blueprint: bp(), id: p.a.id, ...style() })) } catch (e) { setErr(String(e.message || e)); setBusy('') }
  }
  const onDrop = (e) => { e.preventDefault(); const d = drag(); setDrag(null); if (d) reorder(d.from, dropIndex(d.from, d.over, d.below)) }
  p.api?.({ setStyle: (x) => { setStyle(x); if (bp()) check(bp()) } })

  return (
    <section class="bp" aria-label={ta('st.bp')} data-testid="blueprint" aria-busy={!!busy()} onKeyDown={(e) => { if (e.key === 'Escape' && !e.defaultPrevented) { e.stopPropagation(); p.onClose() } }}>
      <header class="bp-top">
        <div><h2>{bp()?.title || ta('st.bp')}</h2><p>{busy() === 'plan' ? ta('st.bp_busy') : bp() ? ta('st.bp_n', { n: bp().sections.length }) : ''}</p></div>
        <button type="button" class="ax-btn" onClick={p.onClose}>{ta('st.bp_cancel')}</button>
        <button type="button" class="ax-btn main" disabled={!bp() || !!busy()} onClick={create} data-testid="blueprint-create">{ta(busy() === 'make' ? 'st.bp_making' : 'st.bp_make')}</button>
      </header>
      <Show when={err()}><p class="ax-note warn" role="alert">{err()} <Show when={!bp()}><button type="button" class="ax-btn" onClick={plan}>{t('err.retry')}</button></Show></p></Show>
      <Show when={busy() === 'plan'}><ul class="bp-list" aria-hidden="true"><For each={[0, 1, 2]}>{(i) => <li class="bp-item ghost" style={{ '--i': i }} />}</For></ul></Show>
      <Show when={bp()}>
        <ol class="bp-list" ref={list}>
          <For each={bp().sections}>{(s, i) => (
            <li class="bp-item" tabindex="0" draggable="true" aria-label={`${i() + 1}. ${s.title || ta(`st.l_${s.layout_id}`)}`} aria-describedby="bp-keys" data-section={s.id}
              classList={{ dragging: drag()?.from === i(), before: drag()?.over === i() && !drag().below, after: drag()?.over === i() && drag().below }}
              onDragStart={(e) => { if (e.target.closest?.('input')) { e.preventDefault(); return } e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', s.id); setDrag({ from: i(), over: -1 }) }}
              onDragOver={(e) => { if (!drag()) return; e.preventDefault(); const r = e.currentTarget.getBoundingClientRect(); setDrag({ ...drag(), over: i(), below: e.clientY > r.top + r.height / 2 }) }}
              onDragEnd={() => setDrag(null)} onDrop={onDrop}
              onKeyDown={(e) => { if (e.altKey && ['ArrowUp', 'ArrowDown'].includes(e.key)) { e.preventDefault(); reorder(i(), i() + (e.key === 'ArrowUp' ? -1 : 1), true) } }}>
              <span class="bp-thumb" aria-hidden="true"><Show when={data().previews[s.id]}>{(svg) => <img alt="" draggable={false} src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg())}`} />}</Show></span>
              <div class="bp-main">
                <span class="bp-line"><b>{i() + 1}</b>
                  <input aria-label={ta('st.bp_title')} value={s.title || ''} maxLength={120} placeholder={ta(`st.l_${s.layout_id}`)} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} onChange={(e) => title(s, e.currentTarget.value)} />
                  <IconBtn icon="trash" label={t('uic.remove')} disabled={bp().sections.length < 2} onClick={() => check(removeSection(bp(), s.id))} /></span>
                <span class="bp-layouts" role="radiogroup" aria-label={ta('st.bp_layout')}>
                  <For each={layouts(s)}>{(id) => (
                    <button type="button" role="radio" aria-checked={id === s.layout_id} title={ta(`st.l_${id}`)} aria-label={ta(`st.l_${id}`)} disabled={!!busy()} onClick={() => relayout(s, id)} data-layout-id={id}><Shape id={id} /></button>
                  )}</For>
                </span>
              </div>
            </li>
          )}</For>
        </ol>
        <p class="bp-keys" id="bp-keys">{ta('st.bp_keys')}</p>
      </Show>
      <div class="pmn-sr-only" role="status" aria-live="polite">{say()}</div>
    </section>
  )
}
