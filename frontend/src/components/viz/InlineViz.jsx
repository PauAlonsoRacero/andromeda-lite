/**
 * InlineViz.jsx — gráfico del chat con sus acciones (1.2). ChartBlock dibuja; aquí van los datos, la selección, la edición y la salida.
 *  · Con `source`, los datos no los escribe el modelo: se calculan al pulsar «Cargar datos» y se enseña la consulta.
 *  · Elegir un dato (ratón, dedo o teclado) lo resalta en los gráficos del mismo mensaje y permite preguntar por él.
 *  · Todo lo que ofrece el ratón está en el menú o en el teclado; nada depende de pasar por encima.
 */
import { For, Show, createEffect, createMemo, createSignal, createUniqueId, onCleanup, onMount } from 'solid-js'
import ChartBlock from '../ChartBlock.jsx'
import ItemMenu from '../ItemMenu.jsx'
import { toast } from '../Toaster.jsx'
import { checkChart, lintChart } from '../../services/chartspec.js'
import { brushSpec, maskSpec, pointText, switchType, switchableTypes } from '../../services/vizops.js'
import { chartSvg, saveExport, savePng, saveSvg, svgToPng, toBase64, vizPost } from '../../services/vizsave.js'
import { activateViz, releaseViz, vizGroup } from '../../stores/viz.js'
import { setPendingPrompt } from '../../stores/chat.js'
import { forcedModel } from '../../stores/activeModel.js'
import { vt } from '../../viz/vizText.js'
import '../../styles/viz.css'

const mismoArchivo = (a, b) => a && b && JSON.stringify([a.file, a.sheet, a.where]) === JSON.stringify([b.file, b.sheet, b.where])

export default function InlineViz(props) {
  const id = createUniqueId()
  let el, menuBtn, input
  const [base, setBase] = createSignal(props.spec)
  const [prov, setProv] = createSignal(null)
  const [type, setType] = createSignal(null)
  const [masked, setMasked] = createSignal(false)
  const [mono, setMono] = createSignal(false)
  const [cursor, setCursor] = createSignal(-1)
  const [menu, setMenu] = createSignal(false)
  const [editing, setEditing] = createSignal(false)
  const [busy, setBusy] = createSignal('')
  const [error, setError] = createSignal('')
  const [undo, setUndo] = createSignal(null)
  const [group, setGroup] = createSignal(null)

  const pending = () => !!base().source && !base().series.length
  const typed = createMemo(() => (type() ? switchType(base(), type()) : base()))
  const brush = () => group()?.brush()
  const order = () => group()?.charts().findIndex(c => c.id === id) ?? -1
  // Un gráfico hermano con cubo se recalcula para la selección; sin cubo, solo se resalta la misma etiqueta.
  const linked = createMemo(() => {
    const b = brush(), g = group()
    if (!b || b.id === id || pending() || !typed().source) return null
    const c = g.cube(), i = c?.ids.indexOf(b.id) ?? -1, j = c?.ids.indexOf(id) ?? -1
    if (i < 0 || j < 0) return null
    const r = brushSpec(c, i, b.label, j, typed())
    if (!r || r.labels.length < (typed().type === 'line' ? 2 : 1)) return null
    const k = checkChart({ ...typed(), annotations: [], band: null, labels: r.labels, series: [{ name: typed().series[0].name, values: r.values }] }, { resolved: true })
    return k.ok ? k.spec : null
  })
  const view = createMemo(() => { const s = linked() || typed(); return masked() ? maskSpec(s, { item: vt('viz.mask_item'), series: vt('viz.mask_series') }) : s })
  const points = createMemo(() => {
    const s = view()
    if (s.type === 'scatter') return s.series.flatMap(x => x.points.map(p => ({ series: x.name, x: p.x, y: p.y })))
    return s.series.flatMap(x => x.values.map((value, i) => ({ series: x.name, label: s.labels[i], value })))
  })
  const same = (a, b) => !!a && !!b && a.series === b.series && a.label === b.label && a.x === b.x && a.y === b.y
  const [picked, setPicked] = createSignal(null)
  const isSel = (p) => same(p, picked()) || same(p, points()[cursor()])
  const isDim = (p) => {
    if (picked()) return p.label !== undefined ? p.label !== picked().label : !same(p, picked())
    const b = brush()
    return !!b && !linked() && !masked() && p.label !== undefined && base().labels.includes(b.label) && p.label !== b.label
  }

  // La etiqueta real (sin anonimizar) de lo elegido: es la que se busca en los demás gráficos.
  const realLabel = (p) => { const i = view().labels.indexOf(p.label); return i < 0 ? undefined : (linked() || typed()).labels[i] }
  function choose(p) {
    activateViz(ctl)
    if (same(p, picked())) return clear()
    setPicked(p)
    const label = p.label !== undefined ? realLabel(p) : undefined
    if (label !== undefined && group()) { group().setBrush({ id, label }); loadCube() }
  }
  function clear() { setPicked(null); setCursor(-1); if (brush()?.id === id) group().setBrush(null) }
  createEffect(() => { const b = brush(); if (b && b.id !== id) setPicked(null) })

  async function loadCube() {
    const g = group(), mine = base().source
    const others = g.charts().filter(c => c.spec().series.length && mismoArchivo(c.spec().source, mine))
    if (others.length < 2 || others.length > 6) return
    const ids = others.map(c => c.id), key = JSON.stringify(others.map(c => c.spec().source))
    if (g.cube()?.key === key || g.loading === key) return
    g.loading = key
    try { g.setCube({ ...(await (await vizPost('cube', { specs: others.map(c => c.spec()) })).json()), ids, key }) }
    catch { /* demasiadas combinaciones o archivo cambiado: queda el resalte por etiqueta */ }
    finally { g.loading = '' }
  }

  async function run(what, fn) {
    if (busy()) return
    setBusy(what); setError('')
    try { await fn() } catch (e) { setError(e.message || String(e)) } finally { setBusy('') }
  }
  const load = () => run('load', async () => {
    const r = await (await vizPost('resolve', { spec: base() })).json()
    setBase(r.spec); setProv(r.provenance)
  })
  const edit = () => run('edit', async () => {
    const instruction = input.value.trim()
    if (!instruction) return
    const before = { spec: base(), prov: prov(), type: type() }
    const r = await (await vizPost('edit', { spec: typed(), instruction, model: forcedModel() })).json()
    let next = r.spec, p = prov()
    if (next.source && !next.series.length) { const d = await (await vizPost('resolve', { spec: next })).json(); next = d.spec; p = d.provenance }
    clear(); setType(null); setBase(next); setProv(p); setUndo(before); setEditing(false)
  })
  const revert = () => { const u = undo(); clear(); setBase(u.spec); setProv(u.prov); setType(u.type); setUndo(null) }
  const out = (what, fn) => run(what, async () => { await fn(); toast.success(vt('viz.saved')) })
  const svg = () => chartSvg(el, view().title)
  const title = () => view().title
  const office = (f) => out(f, async () => saveExport(view(), f, { masked: masked() || !!linked(), png: f === 'docx' ? await toBase64(await svgToPng(svg())) : null }))

  const TYPE_KEYS = { bar: 'viz.bar', line: 'viz.line', pie: 'viz.pie' }
  const items = () => [
    ...switchableTypes(base()).filter(k => k !== typed().type).map(k => ({ id: 'type:' + k, label: vt(TYPE_KEYS[k]) })),
    { id: 'edit', label: vt('viz.edit') },
    { sep: true },
    { id: 'mask', label: vt(masked() ? 'viz.unmask' : 'viz.mask') }, { id: 'mono', label: vt(mono() ? 'viz.color' : 'viz.mono') },
    { sep: true },
    ...(masked() ? [] : [{ id: 'pin', label: vt('viz.pin') }]),
    { id: 'export', label: vt('viz.export'), sub: [['png', 'PNG'], ['svg', 'SVG'], ...(view().type === 'scatter' ? [] : [['pptx', 'PowerPoint']]), ['xlsx', 'Excel'], ['docx', 'Word'], ['csv', 'CSV'], ['py', vt('viz.notebook')]].map(([k, label]) => ({ id: k, label })) },
  ]
  function pick(item, sub) {
    setMenu(false)
    if (item.startsWith('type:')) { clear(); setType(item.slice(5)) }
    else if (item === 'edit') { setEditing(true); queueMicrotask(() => input?.focus()) }
    else if (item === 'mask') { clear(); setMasked(!masked()) }
    else if (item === 'mono') setMono(!mono())
    else if (item === 'pin') run('pin', async () => { await vizPost('pin', { spec: typed() }); toast.success(vt('viz.pinned')) })
    else if (sub === 'png') out('png', async () => savePng(await svgToPng(svg()), title()))
    else if (sub === 'svg') out('svg', () => saveSvg(svg(), title()))
    else if (sub) office(sub)
  }

  function onKey(e) {
    const n = points().length
    const go = { ArrowRight: cursor() + 1, ArrowLeft: cursor() - 1, Home: 0, End: n - 1 }[e.key]
    if (go !== undefined) { e.preventDefault(); setCursor(((go % n) + n) % n) }
    else if ((e.key === 'Enter' || e.key === ' ') && cursor() >= 0) { e.preventDefault(); choose(points()[cursor()]) }
    else if (e.key === 'Escape' && (picked() || cursor() >= 0)) { e.stopPropagation(); clear() }
  }
  const spoken = () => { const p = points()[cursor()]; return p ? pointText(view(), p, '{point}: {value}') : '' }
  const ask = () => { setPendingPrompt({ add: pointText(view(), picked(), vt('viz.ask_text')) }); clear() }

  const ctl = {
    labels: () => view().labels,
    run(c) {
      if (c.cmd === 'clear') { clear(); return true }
      if (c.cmd === 'select') { const p = points().find(x => x.label === c.label); if (p && !same(p, picked())) choose(p); return !!p }
      if (switchableTypes(base()).includes(c.cmd)) { clear(); setType(c.cmd); return true }
      return false
    },
  }
  onMount(() => {
    const g = vizGroup(el)
    g.setCharts(l => [...l, { id, spec: base }])
    setGroup(g)
    onCleanup(() => { g.setCharts(l => l.filter(c => c.id !== id)); if (g.brush()?.id === id) g.setBrush(null) })
  })
  onCleanup(() => releaseViz(ctl))

  return (
    <div class="viz" ref={el} onPointerDown={() => activateViz(ctl)} onFocusIn={() => activateViz(ctl)}>
      <Show when={!pending()} fallback={
        <div class="chart-block viz-load">
          <div class="chart-title">{base().title || base().source.file}</div>
          <p class="viz-note">{vt('viz.load_note', { file: base().source.file })}</p>
          <button class="btn btn-glass" onClick={load} disabled={!!busy()}>{busy() ? vt('viz.loading') : vt('viz.load')}</button>
        </div>}>
        <div class="viz-stage" tabindex="0" role="application" aria-label={vt('viz.keys')} onKeyDown={onKey}>
          <ChartBlock spec={view()} onPick={choose} isSel={isSel} isDim={isDim} mono={mono()} />
        </div>
        <button ref={menuBtn} class="viz-more" aria-haspopup="menu" aria-expanded={menu()} aria-label={vt('viz.actions')} title={vt('viz.actions')} onClick={() => setMenu(!menu())}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="3" cy="8" r="1.4" /><circle cx="8" cy="8" r="1.4" /><circle cx="13" cy="8" r="1.4" /></svg>
        </button>
        <Show when={menu()}><ItemMenu anchor={menuBtn} items={items()} onPick={pick} onClose={() => setMenu(false)} /></Show>
        <span class="sr-only" aria-live="polite">{spoken()}</span>

        <Show when={picked()}>
          <div class="viz-row"><span>{pointText(view(), picked(), '{point}: {value}')}</span>
            <button class="mx-link" onClick={ask}>{vt('viz.ask')}</button><button class="mx-link" onClick={clear}>{vt('viz.clear')}</button></div>
        </Show>
        <Show when={linked()}><p class="viz-note">{vt('viz.filtered', { value: masked() ? '•••' : brush().label })}</p></Show>
        <Show when={editing()}>
          <form class="viz-row" onSubmit={e => { e.preventDefault(); edit() }}>
            <input ref={input} class="viz-input" maxlength="500" placeholder={vt('viz.edit_ph')} aria-label={vt('viz.edit')} disabled={busy() === 'edit'} onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); setEditing(false) } }} />
            <button class="btn btn-glass" disabled={!!busy()}>{busy() === 'edit' ? vt('viz.editing') : vt('viz.apply')}</button>
          </form>
        </Show>
        <Show when={undo()}><div class="viz-row"><span>{vt('viz.changed')}</span><button class="mx-link" onClick={revert}>{vt('viz.undo')}</button></div></Show>
        <Show when={lintChart(typed()).length}><ul class="viz-note viz-lint"><For each={lintChart(typed())}>{c => <li>{vt('viz.lint_' + c)}</li>}</For></ul></Show>
        <Show when={prov() && !masked()}>
          <details class="chart-table viz-prov"><summary>{vt('viz.prov')}</summary>
            <dl>
              <dt>{vt('viz.prov_file')}</dt><dd>{prov().file} · SHA-256 {prov().sha256.slice(0, 16)}…</dd>
              <dt>{vt('viz.prov_date')}</dt><dd>{new Date(prov().extracted_at).toLocaleString()}</dd>
              <dt>{vt('viz.prov_check')}</dt><dd>{vt('viz.prov_ok', { metric: prov().metric })}</dd>
              <Show when={prov().drawn < prov().groups}><dt>{vt('viz.prov_points')}</dt><dd>{prov().drawn} / {prov().groups}</dd></Show>
              <dt>SQL</dt><dd><code>{prov().sql}</code></dd>
            </dl>
          </details>
        </Show>
      </Show>
      <Show when={error()}><p class="viz-note viz-error" role="alert">{error()}</p></Show>
    </div>
  )
}
