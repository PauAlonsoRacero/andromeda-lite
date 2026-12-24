/**
 * SheetEnv.jsx — Hoja (UX-011 F1, ART2-012): rejilla ARIA accesible y virtualizada.
 *  · role=grid con UNA parada de tabulación (tabindex itinerante); flechas, Inicio/Fin, Re Pág/Av Pág, Ctrl+flechas navegan.
 *  · Edición en la propia celda (Enter/F2 o escribir), barra de fórmulas sincronizada; Enter/Tab confirman y avanzan, Esc cancela.
 *  · Solo se pintan las filas visibles (+ margen); los valores salen de GET /api/art/{id}/values?rev= (sin descarga auditada, con caché).
 *  · Pestañas del libro (v2) y formato condicional ya validado por el servidor (se vuelve a validar al pintar).
 * No importa componentes de otros tipos; lo común está en ../shared/.
 */
import { createSignal, createEffect, createMemo, For, Show, onCleanup, onMount } from 'solid-js'
import { t, lang } from '../../stores/i18n.js'
import { chartUrl } from '../studio/studio.js'
import { tp } from '../../services/pmnText.js'
import './sheet.css'
import {
  ROW_H, MAX_ROWS, colName, cellRef, quoteSheet, opCelda, esError, isV2, sheetsOf, activeIndex, nextSheetName, rawOf, colType, cfStyle,
  visibleWindow, scrollToRow, nextCell, afterCommit, editStart, valuesUrl, valuesAction, sheetSelectionRef,
  NUMBER_FORMATS, ARROWS, mostrarCon, barStyle, tableAround, newChart, chartAt, viewOp,
} from './sheetgrid.js'
import { setActiveSelection } from '../shared/selstate.js'
import { fillColumn, fillRange, CUSTOM_MAX } from '../shared/envutils.js'
import { forcedModel } from '../../stores/activeModel.js'
import { ta } from '../shared/art2Text.js'
import { Dock, DockNote, IconBtn, PillSep, Popover, useEnv } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import Icon from '../../components/Icon.jsx'

/** Colores de fondo y de texto para una celda (los mismos en claro y en oscuro: viajan con la hoja). */
const FILLS = ['#fff3bf', '#ffd8a8', '#ffc9c9', '#eebefa', '#d0bfff', '#a5d8ff', '#b2f2bb', '#dee2e6']
const INKS = ['#212529', '#c92a2a', '#d9480f', '#2b8a3e', '#1864ab', '#5f3dc4', '#868e96', '#ffffff']

export default function SheetEnv(p) {
  const env = useEnv()
  const [vals, setVals] = createSignal(null)               // {revision, sheets:[{name, values, format}], cycles}
  const [tabName, setTabName] = createSignal(null)
  // El cursor inicial da acceso al teclado, pero no restringe al agente a A1.
  const [picked, setSel] = createSignal(null)
  const sel = () => picked() || [0, 0]
  const [edit, setEdit] = createSignal(null)               // null | {draft, bar}
  const [aviso, setAviso] = createSignal('')
  // ART2-009: la celda activa (con su pestaña en hojas v2) se publica como selección estructurada para el agente.
  createEffect(() => {
    const ref = picked() && sheetSelectionRef(content(), sheet().name, picked(), p.a.revision)
    setActiveSelection(ref ? { ref, snippet: `${sheet().name}!${ref.range}`.slice(0, 200) } : null)
  })
  onCleanup(() => setActiveSelection(null))
  const [top, setTop] = createSignal(0)
  const [vh, setVh] = createSignal(420)
  let scroller

  const content = () => p.a.content
  const v2 = () => isV2(content())
  const sheets = () => sheetsOf(content())
  const sheet = () => sheets().find((s) => s.name === tabName()) || sheets()[activeIndex(content())]
  const nCols = () => sheet().columns
  const nRows = () => Math.min(MAX_ROWS, Math.max(sheet().rows.length + 20, 30))      // al editar la última fila aparecen más
  const cols = () => Array.from({ length: nCols() }, (_, i) => i)
  const book = () => vals()?.sheets?.find((s) => s.name === sheet().name)
  const values = () => book()?.values || []
  const win = createMemo(() => visibleWindow({ scrollTop: top(), viewportH: vh(), total: nRows() }))
  // Cabecera fija: las primeras filas (y columnas) se quedan a la vista; el resto se virtualiza como siempre.
  const frozen = () => Math.min(20, sheet().freeze?.rows || 0)
  const frozenRows = () => Array.from({ length: frozen() }, (_, i) => i)
  const rowsShown = () => { const a = Math.max(win().start, frozen()); return Array.from({ length: Math.max(0, win().end - a) }, (_, i) => a + i) }
  const padTop = () => Math.max(0, win().start - frozen()) * ROW_H
  let grid
  const [lefts, setLefts] = createSignal([])               // borde izquierdo de cada columna, para fijarlas y para colocar los gráficos
  const measure = () => { if (grid) setLefts(Array.from(grid.querySelectorAll('.head > [data-col]'), (x) => x.offsetLeft)) }
  createEffect(() => { nCols(); sheet().name; requestAnimationFrame(measure) })
  const charts = () => (v2() && sheet().charts) || []
  const sheetNo = () => sheets().findIndex((s) => s.name === sheet().name)
  const place = (g, i) => {
    const [r, c] = chartAt(g, i), xs = lefts(), last = xs.length - 1
    return { left: `${c <= last ? xs[c] : (xs[last] || 48) + (c - last) * (last > 0 ? xs[last] - xs[last - 1] : 104)}px`, top: `${(r + 1) * ROW_H + 4}px` }
  }
  const change = async (ops) => { setAviso(''); try { await p.aplicar(ops) } catch (e) { setAviso(e?.message || tp('pmn.sh_rejected')) } }
  const addChart = (kind) => {
    const g = newChart(values(), sel(), kind, charts(), sheet().cols)
    if (!g) { setAviso(ta('st.sh_no_numbers')); return }
    change([viewOp(sheet(), v2(), { charts: [...charts(), g] })])
  }
  const setNumber = (format) => change([{ op: 'col_type', ...(v2() ? { sheet: sheet().name } : {}), column: colName(sel()[1]), type: colType(sheet(), sel()[1]), ...(sheet().cols?.[sel()[1]]?.options ? { options: sheet().cols[sel()[1]].options } : {}), ...(format ? { format } : {}) }])
  /** Escala, barras o iconos en los números de la columna activa; elegir lo que ya hay lo quita. */
  const highlight = (op) => {
    const c = sel()[1], b = tableAround(values(), sel())
    if (!b) { setAviso(ta('st.sh_no_numbers')); return }
    const range = `${cellRef(b[0] + 1, c)}:${cellRef(b[2], c)}`
    const rules = sheet().cf || [], same = rules.some((x) => x.op === op && x.range === range)
    const rest = rules.filter((x) => !(['scale', 'bar', 'icons'].includes(x.op) && x.range === range))
    change([{ op: 'cf_set', ...(v2() ? { sheet: sheet().name } : {}), rules: same ? rest : [...rest, { range, op }] }])
  }

  // Valores: una petición por revisión (inmutable en el servidor); si llega una nueva, se cancela la anterior.
  createEffect(() => {
    const id = p.a.id
    const rev = p.a.revision
    const ac = new AbortController()
    onCleanup(() => ac.abort())
    fetch(valuesUrl(id, rev), { signal: ac.signal }).then(async (r) => {
      const a = valuesAction(r.status)
      if (a === 'use') setVals(await r.json())
      else if (a === 'error') setVals(null)
    }).catch(() => {})
  })

  onMount(() => {
    if (scroller && typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(() => { setVh(Math.max(120, scroller.clientHeight - ROW_H)); measure() })
      ro.observe(scroller)
      onCleanup(() => ro.disconnect())
    }
    if (scroller) setVh(Math.max(120, (scroller.clientHeight || 420) - ROW_H))
  })

  const focusCell = (r, c) => requestAnimationFrame(() => scroller?.querySelector(`[data-r="${r}"][data-c="${c}"]`)?.focus({ preventScroll: true }))
  const go = (rc) => {
    setSel(rc)
    if (scroller) {
      const st = scrollToRow(rc[0], { scrollTop: scroller.scrollTop, viewportH: vh() })
      if (st !== scroller.scrollTop) { scroller.scrollTop = st; setTop(st) }
    }
    focusCell(rc[0], rc[1])
  }

  const write = async (r, c, raw) => {
    setAviso('')
    try { await p.aplicar([opCelda(r, c, raw, { sheet: sheet().name, v2: v2(), colType: colType(sheet(), c) })]) } catch (e) { setAviso(e?.message || tp('pmn.sh_rejected')) }
  }
  const commit = (how) => {
    const e = edit()
    if (!e) return
    const [r, c] = sel()
    setEdit(null)
    if (e.draft !== rawOf(sheet(), r, c)) write(r, c, e.draft)
    if (how !== 'blur') go(afterCommit([r, c], how, { rows: nRows(), cols: nCols() }))
  }
  const cancel = () => { setEdit(null); const [r, c] = sel(); focusCell(r, c) }
  const startEdit = (o) => {
    const [r, c] = sel()
    if (o.clear) { write(r, c, ''); return }
    setEdit({ draft: o.replace ? o.text : rawOf(sheet(), r, c), bar: false })
  }
  const toggle = (r, c) => write(r, c, !(values()[r]?.[c] === true))

  const onKey = (e) => {
    if (edit()) return
    const [r, c] = sel()
    const nav = nextCell([r, c], e.key, { rows: nRows(), cols: nCols(), ctrl: e.ctrlKey || e.metaKey, page: Math.max(1, Math.floor(vh() / ROW_H) - 1) })
    if (nav) { e.preventDefault(); go(nav); return }
    if (e.key === ' ' && ['checkbox', 'boolean'].includes(colType(sheet(), c))) { e.preventDefault(); toggle(r, c); return }
    const es = editStart(e)
    if (es && !(e.key === 'Enter' && ['checkbox', 'boolean'].includes(colType(sheet(), c)))) { e.preventDefault(); startEdit(es) }
  }
  const onEditKey = (e) => {
    if (e.key === 'Enter') { e.preventDefault(); commit(e.shiftKey ? 'shift-enter' : 'enter') }
    else if (e.key === 'Tab') { e.preventDefault(); commit(e.shiftKey ? 'shift-tab' : 'tab') }
    else if (e.key === 'Escape') { e.preventDefault(); cancel() }
  }
  const barText = () => (edit() ? edit().draft : rawOf(sheet(), sel()[0], sel()[1]))
  // 15-dic: rellenar con IA la columna de la celda activa, fila a fila (propuesta que se revisa y se aplica con el parche normal)
  const [fill, setFill] = createSignal(null)          // null | {instr, busy?, error?, ops?, asked?}
  const pedirRelleno = async () => {
    const f = fill()
    if (!f?.instr?.trim() || f.busy) return
    const rng = fillRange(sheet(), sel())
    setFill({ ...f, busy: true, error: '', ops: null })
    try {
      const d = await fillColumn(p.a.id, { ...rng, sheet: v2() ? sheet().name : '', instruction: f.instr, model: forcedModel() || '' })
      setFill({ ...f, busy: false, ops: d.ops || [], asked: d.asked })
    } catch (e) { setFill({ ...f, busy: false, error: String(e?.message || 'error') }) }
  }
  const aplicarRelleno = async () => {
    const ops = fill()?.ops
    if (!ops?.length) return
    try { await p.aplicar(ops); setFill(null) } catch (e) { setAviso(e?.message || tp('pmn.sh_rejected')) }
  }
  /** Formato de la celda activa: el mismo «format_range» tipado que usa Andromeda. */
  const style = () => book()?.format?.[cellRef(...sel())] || {}
  const format = async (st) => {
    setAviso('')
    try { await p.aplicar([{ op: 'format_range', range: v2() ? `${quoteSheet(sheet().name)}!${cellRef(...sel())}` : cellRef(...sel()), style: { ...style(), ...st } }]) } catch (e) { setAviso(e?.message || tp('pmn.sh_rejected')) }
  }
  const addSheet = async () => {
    const name = nextSheetName(content())
    setAviso('')
    try { await p.aplicar([{ op: 'sheet_add', name }]); setTabName(name) } catch (e) { setAviso(e?.message || tp('pmn.sh_rejected')) }
  }

  const mark = (r, c) => book()?.format?.[cellRef(r, c)]
  const cellStyle = (r, c) => [cfStyle(book()?.format, cellRef(r, c)), barStyle(mark(r, c)), c < (sheet().freeze?.cols || 0) ? `position:sticky;left:${lefts()[c] || 0}px;z-index:1;background-color:var(--env-paper)` : ''].filter(Boolean).join(';')
  const row = (r) => (
      <div role="row" aria-rowindex={r + 2} class="art-sheet-row" classList={{ frozen: r < frozen() }} style={r < frozen() ? { top: `${(r + 1) * ROW_H}px` } : undefined}>
        <div role="rowheader" class="art-sheet-rh" aria-colindex="1">{r + 1}</div>
        <For each={cols()}>{(c) => {
          const on = () => sel()[0] === r && sel()[1] === c
          const v = () => mostrarCon(sheet(), values(), r, c, lang())
          const isEd = () => on() && edit() && !edit().bar
          const ct = () => colType(sheet(), c)
          return (
            <div role="gridcell" aria-colindex={c + 2} aria-selected={on()} data-r={r} data-c={c} data-cell={cellRef(r, c)} tabindex={on() ? 0 : -1}
              class="art-sheet-cell" classList={{ on: on(), err: esError(v()), num: typeof values()[r]?.[c] === 'number' }}
              style={cellStyle(r, c)}
              onFocus={() => { if (!on() && !edit()) setSel([r, c]) }}
              onMouseDown={() => { if (edit() && !on()) commit('blur'); setSel([r, c]) }}
              onDblClick={() => { setSel([r, c]); startEdit({ replace: false }) }}>
              <Show when={isEd()} fallback={<><Show when={ARROWS[mark(r, c)?.icon]}><span class="art-sheet-ico" data-i={mark(r, c).icon} aria-hidden="true">{ARROWS[mark(r, c).icon]}</span></Show>{v()}</>}>
                <Show when={ct() === 'select' && sheet().cols?.[c]?.options} fallback={
                  <input class="art-sheet-cell-in" aria-label={tp('pmn.sh_cell_edit')} value={edit().draft}
                    ref={(el) => queueMicrotask(() => { el.focus(); el.setSelectionRange(el.value.length, el.value.length) })}
                    onInput={(e) => setEdit({ draft: e.target.value, bar: false })} onKeyDown={onEditKey} onBlur={() => commit('blur')} />}>
                  <select class="art-sheet-cell-in" aria-label={tp('pmn.sh_cell_edit')} value={edit().draft}
                    ref={(el) => queueMicrotask(() => el.focus())}
                    onChange={(e) => setEdit({ draft: e.target.value, bar: false })} onKeyDown={onEditKey} onBlur={() => commit('blur')}>
                    <option value="" />
                    <For each={sheet().cols[c].options}>{(o) => <option value={o}>{o}</option>}</For>
                  </select>
                </Show>
              </Show>
            </div>
          )
        }}</For>
      </div>
  )

  return (
    <div class="art-sheet">
      <div class="art-sheet-bar">
        <b class="art-sheet-ref">{cellRef(sel()[0], sel()[1])}</b>
        <input class="art-sheet-input" aria-label={tp('pmn.sh_formula_bar')} value={barText()}
          onFocus={() => { if (!edit()) setEdit({ draft: rawOf(sheet(), sel()[0], sel()[1]), bar: true }) }}
          onInput={(e) => setEdit({ draft: e.target.value, bar: true })}
          onKeyDown={onEditKey} />
      </div>
      <Show when={fill()}>
        <form class="art2-ask" role="group" aria-label={ta('sheet.fill', { col: colName(sel()[1]) })} onSubmit={(e) => { e.preventDefault(); pedirRelleno() }}>
          <input value={fill().instr} maxLength={CUSTOM_MAX} placeholder={ta('sheet.fill_ph')} aria-label={ta('sheet.fill_ph')}
            onInput={(e) => setFill({ ...fill(), instr: e.currentTarget.value })} />
          <small>{ta('sheet.fill_d')}</small>
          <div class="ax-chips">
            <button class="ax-chip" type="submit" disabled={fill().busy || !fill().instr.trim()}>{fill().busy ? ta('art2.util_busy') : ta('sheet.fill_go')}</button>
            <Show when={fill().ops?.length}><button class="ax-chip" type="button" onClick={aplicarRelleno}>{ta('sheet.fill_apply', { n: fill().ops.length })}</button></Show>
            <button class="ax-chip" type="button" onClick={() => setFill(null)}>{t('uic.remove')}</button>
          </div>
          <Show when={fill().error}><p class="ax-note" role="alert">{ta('art2.util_err')} {fill().error}</p></Show>
          <Show when={fill().ops && !fill().ops.length}><p class="ax-note">{ta('sheet.fill_none')}</p></Show>
          <Show when={fill().ops?.length}>
            <ol class="art2-fill-list"><For each={fill().ops}>{(o) => <li><b>{o.ref}</b> {o.value}</li>}</For></ol>
          </Show>
        </form>
      </Show>
      <DockNote text={aviso() || (vals()?.cycles?.length ? `${tp('pmn.sh_cycle')}: ${vals().cycles.join(', ')}` : '')} />
      <p class="pmn-sr-only" id="art-sheet-hint">{tp('pmn.sh_hint')}</p>
      <div class="art-sheet-scroll" role="tabpanel" id="art-sheet-scroll" aria-labelledby={`art-sheet-scroll-tab-${encodeURIComponent(sheet().name)}`} ref={scroller} onScroll={(e) => setTop(e.currentTarget.scrollTop)}>
        <div class="art-sheet-grid2" ref={grid} role="grid" aria-label={t('studio.type_sheet')} aria-describedby="art-sheet-hint" aria-rowcount={nRows() + 1}
          aria-colcount={nCols() + 1} style={{ '--ncols': nCols() }} onKeyDown={onKey}>
          <div role="row" aria-rowindex="1" class="art-sheet-row head">
            <div role="columnheader" class="art-sheet-corner" aria-colindex="1" />
            <For each={cols()}>{(c) => <div role="columnheader" data-col={c} aria-colindex={c + 2}>{colName(c)}</div>}</For>
          </div>
          <Show when={frozen()}><div role="rowgroup" class="art-sheet-frozen"><For each={frozenRows()}>{row}</For></div></Show>
          <div role="rowgroup" style={{ 'padding-top': `${padTop()}px`, 'padding-bottom': `${win().padBottom}px` }}>
            <For each={rowsShown()}>{row}</For>
          </div>
          <For each={charts()}>{(g, i) => (
            <figure class="art-sheet-chart" style={{ ...place(g, i()), ...(content().theme ? { background: content().theme.background, color: content().theme.text } : {}) }}>
              <Show when={g.title}><figcaption>{g.title}</figcaption></Show>
              <img src={chartUrl(p.a.id, `${sheetNo()}.${i()}`, p.a.revision)} alt={g.title || ta(`st.sh_c_${g.kind || 'bar'}`)} />
              <IconBtn icon="close" class="xs" label={t('uic.remove')} onClick={() => change([viewOp(sheet(), v2(), { charts: charts().filter((_, k) => k !== i()) })])} />
            </figure>
          )}</For>
        </div>
      </div>
      <Show when={env.empty() && !edit()}><EmptyStart a={p.a} strip /></Show>
      <div class="art-sheet-tabs" role="tablist" aria-label={tp('pmn.sh_tabs')}>
        <For each={sheets()}>{(s) => (
          <button class="art-sheet-tab" role="tab" aria-controls="art-sheet-scroll" id={`art-sheet-scroll-tab-${encodeURIComponent(s.name)}`} aria-selected={s.name === sheet().name} tabindex={s.name === sheet().name ? 0 : -1}
            classList={{ on: s.name === sheet().name }} onClick={() => { setTabName(s.name); setSel(null); setTop(0); if (scroller) scroller.scrollTop = 0 }}>{s.name}</button>
        )}</For>
        <button class="art-sheet-tab add" aria-label={tp('pmn.sh_add_sheet')} onClick={addSheet}>+</button>
      </div>
      <Dock>
        <IconBtn icon="bold" tool="bold" label={ta('gen.bold')} pressed={!!style().bold} onClick={() => format({ bold: !style().bold })} />
        <For each={[['bg', 'fill', FILLS], ['color', 'text', INKS]]}>{([key, icon, list]) => (
          <Popover label={ta(key === 'bg' ? 'gen.fill' : 'gen.color')} button={<Icon name={icon} size={16} />}>
            {(close) => <div class="ax-colors"><For each={list}>{(c) => (
              <button type="button" style={{ background: c }} aria-label={c} aria-pressed={style()[key] === c} onClick={() => { format({ [key]: c }); close() }} />)}</For></div>}
          </Popover>)}</For>
        <PillSep />
        <Popover label={ta('st.sh_format')} button={<Icon name="hash" size={16} />}>
          {(close) => <><button role="menuitemradio" aria-checked={!sheet().cols?.[sel()[1]]?.format} onClick={() => { setNumber(''); close() }}>{ta('st.sh_f_auto')}</button>
            <For each={NUMBER_FORMATS}>{(f) => <button role="menuitemradio" aria-checked={sheet().cols?.[sel()[1]]?.format === f} onClick={() => { setNumber(f); close() }}>{mostrarCon({ cols: [{ format: f }] }, [[f === 'pct' ? 0.125 : 1234.5]], 0, 0, lang())}</button>}</For></>}
        </Popover>
        <Popover label={ta('st.sh_visual')} button={<Icon name="sliders" size={16} />}>
          {(close) => <><For each={['bar', 'scale', 'icons']}>{(k) => <button role="menuitem" onClick={() => { highlight(k); close() }}>{ta(`st.sh_v_${k}`)}</button>}</For>
            <hr /><button role="menuitemcheckbox" aria-checked={frozen() > 0} onClick={() => { change([viewOp(sheet(), v2(), { freeze: frozen() ? null : { rows: Math.max(1, sheet().header_rows || 1) } })]); close() }}>{ta('st.sh_freeze')}</button></>}
        </Popover>
        <Popover label={ta('st.sh_chart')} button={<Icon name="chart" size={16} />}>
          {(close) => <For each={['bar', 'line', 'pie']}>{(k) => <button role="menuitem" disabled={charts().length >= 8} onClick={() => { addChart(k); close() }}>{ta(`st.sh_c_${k}`)}</button>}</For>}
        </Popover>
        <button type="button" class="ax-ib wide" aria-expanded={!!fill()} onClick={() => setFill(fill() ? null : { instr: '' })} data-testid="sheet-fill"><Icon name="sparkle" size={16} /><span>{ta('sheet.fill', { col: colName(sel()[1]) })}</span></button>
      </Dock>
    </div>
  )
}
