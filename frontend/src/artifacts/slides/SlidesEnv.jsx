/**
 * SlidesEnv.jsx — Presentación: miniaturas a la izquierda (seleccionar, reordenar, duplicar, borrar, añadir) y la diapositiva 16:9
 * editable en el centro, ajustada al hueco. Abajo, añadir texto · imagen · tabla · gráfico · diseños ▾; arriba, presentar, tema y zoom. Presentar a
 * pantalla completa con teclado. Cada cambio es un parche versionado (PPTX/PDF desde «Exportar»).
 * No importa componentes de otros tipos; lo común está en ../shared/.
 */
import { createEffect, createSignal, createMemo, For, Show, Switch, Match, onCleanup } from 'solid-js'
import { Dynamic, Portal } from 'solid-js/web'
import { ta } from '../shared/art2Text.js'
import { setActiveSelection, setViewing } from '../shared/selstate.js'
import { t } from '../../stores/i18n.js'
import { tp } from '../../services/pmnText.js'
import {
  LAYOUTS, THEMES, LIMITS, linesToItems, isThemed, itemsToLines, opText, opSet, opAdd, opDuplicate, opDelete, opMove, opsLayout,
  imageOk, setTableCell, growTable, chartFromText, chartToText, chartSpec,
  masterOf, footerText, imageAssetName, opsImageRef, slideImageSrc, sha256Hex, toBase64, speakerInfo, fmtClock,
  opRemoveField,
} from './slidemodel.js'
import { Dock, ViewTools, DockNote, IconBtn, Popover, ZoomMenu, useEnv } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import { presentKey, chartOk } from '../../services/artifactshell.js'
import { at, call } from '../studio/studio.js'
import { PLAIN, paintSlide, sameField, slideOps } from '../studio/designmode.js'
import ThemedSlide from './ThemedSlide.jsx'
import ChartBlock from '../../components/ChartBlock.jsx'
import Icon from '../../components/Icon.jsx'

const Icon16 = (p) => <Icon name={p.name} size={16} />

const BASE_W = 960

/** El campo crece con su texto, también al cambiar el zoom: un título de dos líneas no se corta. */
function grow(el) {
  let w = 0
  const fit = () => { el.style.height = 'auto'; el.style.height = `${el.scrollHeight}px` }
  const ro = new ResizeObserver(() => { if (el.clientWidth !== w) { w = el.clientWidth; fit() } })
  el.addEventListener('input', fit); ro.observe(el); onCleanup(() => ro.disconnect())
}

/** Una diapositiva pintada con los colores del tema. `edit` = campos editables (lienzo); sin él, miniatura de solo lectura. */
function SlideView(p) {
  const th = () => p.theme || THEMES.claro
  const s = () => p.slide
  const big = () => ['title', 'section'].includes(s().layout)
  const field = (name, value, opts = {}) => (p.edit
    ? <textarea ref={grow} class={`sl-f sl-${name}`} rows={opts.rows || 1} maxLength={opts.max} aria-label={t(`create.slides.f_${name}`)}
        value={value || ''} placeholder={t(`create.slides.ph_${name}`)} onFocus={(e) => p.onFocusField?.(name, e.currentTarget.value)} onChange={(e) => p.onField(name, e.currentTarget.value)} />
    : <div class={`sl-f sl-${name}`}>{opts.list ? (value || []).map((x) => <div>• {x}</div>) : value}</div>)
  const tabla = () => s().table || { header: [], rows: [] }
  const ncol = () => Math.max(1, tabla().header.length, ...tabla().rows.map((r) => r.length))
  return (
    <div class="sl-view" classList={{ 'sl-big': big(), 'sl-edit': !!p.edit }} data-layout={s().layout} data-master={masterOf(th()).bar}
      style={{ '--sl-bg': th().background, '--sl-fg': th().text, '--sl-accent': th().primary }}>
      <span class="sl-bar" aria-hidden="true" />
      <Show when={footerText(p.deckTitle, s(), (p.n || 0) + 1, p.total || 1, th())}>
        <span class="sl-foot" aria-hidden="true">{footerText(p.deckTitle, s(), (p.n || 0) + 1, p.total || 1, th())}</span>
      </Show>
      {field('title', s().title, { max: LIMITS.title })}
      <Switch>
        <Match when={s().layout === 'title'}>{field('subtitle', s().subtitle, { max: LIMITS.subtitle })}</Match>
        <Match when={s().layout === 'bullets'}>
          {p.edit
            ? <textarea class="sl-f sl-bullets" rows="6" aria-label={t('create.slides.f_bullets')} placeholder={t('create.slides.ph_bullets')}
                value={itemsToLines(s().bullets)} onChange={(e) => p.onItems('bullets', e.currentTarget.value)} />
            : field('bullets', s().bullets, { list: true })}
        </Match>
        <Match when={s().layout === 'two_columns'}>
          <div class="sl-cols">
            <For each={['left', 'right']}>{(k) => (p.edit
              ? <textarea class="sl-f sl-col" rows="5" aria-label={t(`create.slides.f_${k}`)} placeholder={t('create.slides.ph_bullets')}
                  value={itemsToLines(s()[k])} onChange={(e) => p.onItems(k, e.currentTarget.value, LIMITS.column, LIMITS.columnItem)} />
              : <div class="sl-f sl-col">{(s()[k] || []).map((x) => <div>• {x}</div>)}</div>)}</For>
          </div>
        </Match>
        <Match when={s().layout === 'quote'}>{field('quote', s().quote, { max: LIMITS.quote, rows: 3 })}</Match>
        <Match when={s().layout === 'image'}>
          <div class="sl-img">
            <Show when={slideImageSrc(s(), p.aid)} fallback={<span class="sl-img-empty">{t('create.slides.no_image')}</span>}>
              <img src={slideImageSrc(s(), p.aid)} alt="" />
            </Show>
            <Show when={p.edit}>
              <label class="ax-btn sl-img-pick">{t('create.slides.pick_image')}
                <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden onChange={(e) => p.onImage(e.currentTarget.files?.[0])} />
              </label>
            </Show>
          </div>
        </Match>
        <Match when={s().layout === 'table'}>
          <table class="sl-table">
            <tbody>
              <For each={[-1, ...tabla().rows.map((_, r) => r)]}>{(r) => (
                <tr><For each={Array.from({ length: ncol() }, (_, c) => c)}>{(c) => {
                  const v = () => (r < 0 ? tabla().header[c] : tabla().rows[r]?.[c]) ?? ''
                  return (
                    <Dynamic component={r < 0 ? 'th' : 'td'}>
                      <Show when={p.edit} fallback={v()}>
                        <input value={v()} maxLength={LIMITS.cell} aria-label={`${r + 2}:${c + 1}`} onChange={(e) => p.onTable(setTableCell(tabla(), r, c, e.currentTarget.value))} />
                      </Show>
                    </Dynamic>
                  )
                }}</For></tr>
              )}</For>
            </tbody>
          </table>
          <Show when={p.edit}>
            <div class="sl-table-actions">
              <button class="ax-btn" onClick={() => { const g = growTable(tabla(), 'row'); if (g) p.onTable(g) }}>+ {t('uic.row')}</button>
              <button class="ax-btn" onClick={() => { const g = growTable(tabla(), 'col'); if (g) p.onTable(g) }}>+ {t('uic.col')}</button>
            </div>
          </Show>
        </Match>
        <Match when={s().layout === 'chart'}>
          <div class="sl-chart">
            <Show when={chartOk(chartSpec(s().chart))} fallback={<span class="sl-img-empty">{t('uic.chart_empty')}</span>}>
              <ChartBlock spec={chartSpec(s().chart)} />
            </Show>
            <Show when={p.edit}>
              <div class="sl-chart-edit">
                <select aria-label={t('uic.chart_kind')} value={s().chart?.kind || 'bar'} onChange={(e) => p.onChart(chartFromText(chartToText(s().chart), e.currentTarget.value))}>
                  <For each={['bar', 'line', 'pie', 'waterfall']}>{(k) => <option value={k}>{t(`uic.w_${k}`)}</option>}</For>
                </select>
                <textarea rows="4" aria-label={t('uic.chart_data')} placeholder={t('uic.chart_data')} value={chartToText(s().chart)}
                  onChange={(e) => p.onChart(chartFromText(e.currentTarget.value, s().chart?.kind))} />
              </div>
            </Show>
          </div>
        </Match>
      </Switch>
    </div>
  )
}

/** Modo presentar: diapositiva a pantalla completa; flechas, espacio, Inicio/Fin; Escape o clic derecho para salir. */
function Presenter(p) {
  const [i, setI] = createSignal(p.start)
  const [speaker, setSpeaker] = createSignal(false)
  const [now, setNow] = createSignal(Date.now())
  const t0 = Date.now()
  const n = () => p.slides.length
  const info = () => speakerInfo(p.slides, i())
  const tick = setInterval(() => setNow(Date.now()), 1000)
  const trigger = document.activeElement
  let dialog
  const onKey = (e) => {
    if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return
    if (e.key === 'Tab') {
      const buttons = [...dialog.querySelectorAll('button:not(:disabled)')]
      const idx = buttons.indexOf(document.activeElement)
      e.preventDefault()
      const next = e.shiftKey ? (idx <= 0 ? buttons.length - 1 : idx - 1) : (idx + 1) % buttons.length
      buttons[next]?.focus()
      return
    }
    if (e.target.closest?.('button') && [' ', 'Enter'].includes(e.key)) return
    if (e.key.toLowerCase() === 's') { e.preventDefault(); setSpeaker(!speaker()); return }
    const r = presentKey(i(), n(), e.key)
    if (r == null) return
    e.preventDefault()
    e.stopPropagation()
    if (r === 'exit') p.onExit()
    else setI(r)
  }
  window.addEventListener('keydown', onKey, true)
  onCleanup(() => {
    window.removeEventListener('keydown', onKey, true)
    clearInterval(tick)
    queueMicrotask(() => { if (trigger?.isConnected) trigger.focus() })
  })
  const view = (k) => p.real ? <ThemedSlide aid={p.aid} n={k} rev={p.rev} slide={p.slides[k]} /> : <SlideView slide={p.slides[k]} theme={p.theme} aid={p.aid} deckTitle={p.deckTitle} n={k} total={n()} />
  return (
    <div class="sl-present" role="dialog" aria-modal="true" aria-label={t('uic.present')} tabindex="-1" ref={el => { dialog = el; queueMicrotask(() => el.focus()) }}
      onClick={() => setI(Math.min(n() - 1, i() + 1))} onContextMenu={(e) => { e.preventDefault(); p.onExit() }}>
      <Show when={!speaker()} fallback={
        <div class="sl-speaker" data-testid="slides-speaker">
          <div class="sl-speaker-cur">{view(info().index)}</div>
          <aside class="sl-speaker-side">
            <p class="sl-speaker-clock" aria-label={tp('pmn.sl_elapsed')}>{fmtClock(now() - t0)}</p>
            <p class="sl-speaker-pos">{info().index + 1} / {info().total}</p>
            <h3>{tp('pmn.sl_next')}</h3>
            <div class="sl-speaker-next">
              <Show when={info().next} fallback={<span>{tp('pmn.sl_last')}</span>}>{view(info().index + 1)}</Show>
            </div>
            <h3>{t('create.slides.notes')}</h3>
            <p class="sl-speaker-notes">{info().notes || tp('pmn.sl_no_notes')}</p>
          </aside>
        </div>}>
        <div class="sl-present-stage">{view(i())}</div>
      </Show>
      <div class="sl-present-controls" onClick={e => e.stopPropagation()}>
        <button aria-label={t('ov.prev')} disabled={i() === 0} onClick={() => setI(i() - 1)}>‹</button>
        <span aria-live="polite" aria-atomic="true">{i() + 1} / {n()}</span>
        <button aria-label={t('ov.next')} disabled={i() >= n() - 1} onClick={() => setI(i() + 1)}>›</button>
        <button aria-pressed={speaker()} title={tp('pmn.sl_speaker')} onClick={() => setSpeaker(!speaker())}>{tp('pmn.sl_speaker')}</button>
        <button aria-label={t('uic.close')} title={t('uic.esc')} onClick={p.onExit}>×</button>
      </div>
    </div>
  )
}

export default function SlidesEnv(p) {
  const design = useEnv().design
  const [sel, setSel] = createSignal(0)
  const [aviso, setAviso] = createSignal('')
  const [zoom, setZoom] = createSignal(null)                 // null = ajustada al hueco
  const [fitted, setFitted] = createSignal(75)
  const scale = () => zoom() ?? fitted()
  /** La diapositiva entera a la vista: mide el hueco del lienzo cada vez que cambia. */
  const watch = (el) => {
    const measure = () => setFitted(Math.max(20, Math.min(125, Math.floor(100 * Math.min((el.clientWidth - 48) / BASE_W, (el.clientHeight - 210) / (BASE_W * 9 / 16))))))
    const ro = new ResizeObserver(measure)
    ro.observe(el); onCleanup(() => ro.disconnect())
  }
  const [presenting, setPresenting] = createSignal(false)
  const slides = () => p.a.content.slides || []
  const i = () => Math.max(0, Math.min(sel(), slides().length - 1))
  const cur = createMemo(() => slides()[i()])
  const theme = () => p.a.content.theme
  const real = () => isThemed(p.a.content)
  // Cada dibujo se pide con la revisión en la que esa diapositiva cambió por última vez: escribir en una no vuelve a pedir las demás.
  const seen = new Map()
  const drawn = createMemo(() => {
    const c = p.a.content, common = JSON.stringify([c.theme, c.title, c.lang])
    return (c.slides || []).map((s, n) => {
      const { notes: _, ...look } = s, k = `${p.a.id}:${n}`, sig = common + JSON.stringify(look), old = seen.get(k)
      if (old?.sig === sig && old.rev <= p.a.revision) return old.rev
      seen.set(k, { sig, rev: p.a.revision })
      return p.a.revision
    })
  })

  const run = async (ops, next, opts) => {
    const list = (Array.isArray(ops) ? ops : [ops]).filter(Boolean)
    if (!list.length) { setAviso(t('uic.limit')); return }
    setAviso('')
    await p.aplicar(list, opts)
    if (next != null) setSel(Math.max(0, next))
  }
  // Barra de diseño: se elige una zona, se ve el cambio al momento y todo se guarda junto.
  const shown = createMemo(() => (design.on() && design.dirty() && cur() ? paintSlide(cur(), design.draft(), i()) : cur()))
  const pick = (z, more) => {
    const plain = PLAIN.includes(z.field), l = cur().look?.[z.field] || {}
    design.pick({ id: `${i()}/${z.field}`, label: ta(`st.fld_${z.field}`), caps: ['color', 'background', 'font', ...(['bullets', 'left', 'right'].includes(z.field) ? ['space'] : [])], max: LIMITS[z.field] || 80,
      ...(plain ? { text: cur()[z.field] || '' } : {}), values: { bold: l.bold ?? z.bold, align: l.align ?? z.align, font: l.font } }, more)
  }
  createEffect(() => design.setAdapter({ byRole: true, same: (x) => sameField(slides(), x.id), background: (id) => `${id.split('/')[0]}/slide`,
    fonts: (g) => (g ? [['heading', g.fonts.heading], ['body', g.fonts.body === g.fonts.heading ? `${g.fonts.body} (${ta('st.f_body')})` : g.fonts.body], ['mono', g.fonts.mono]] : []), save: (dr) => p.aplicar(slideOps(slides(), dr)) }))
  const add = (layout) => run(opAdd(slides(), layout, i()), i() + 1)
  // ART2-009: el campo enfocado es la selección activa (el servidor limita al agente a esa región; solo campos que el servidor admite)
  const onFocusField = (name, v) => { if (/^(title|heading|subtitle|notes|text)$/.test(name)) setActiveSelection({ ref: { kind: 'slide_field', slide: i(), field: name, base_revision: p.a.revision }, snippet: String(v || '').slice(0, 200) }) }
  createEffect(() => setViewing(i()))
  onCleanup(() => { setActiveSelection(null); setViewing(null) })
  const onField = (name, v) => run(opText(i(), name, v), null, { coalesce: true })        // ART2-027: edición de campo → se agrupa en el historial
  const onItems = (k, text, max, len) => run(opSet(i(), k, linesToItems(text, max, len)), null, { coalesce: true })
  const onLink = async (target, v) => {
    const cut = v.indexOf('|'), body = v ? { target, source: v.slice(0, cut), ref: v.slice(cut + 1) } : { target }
    try { const r = await call(at(p.a.id, '/links'), body); setAviso(''); p.onSaved?.({ ...p.a, ...r.artifact }) } catch (e) { setAviso(e.message) }
  }
  let imageTicket = 0
  onCleanup(() => { imageTicket++ })
  const onImage = async file => {
    if (!file) return
    const index = i(), target = cur(), art = p.a, ticket = ++imageTicket
    const valid = () => {
      if (ticket !== imageTicket) return false
      if (art.id === p.a.id && art.revision === p.a.revision && slides()[index] === target) return true
      setAviso(t('act.retry'))
      return false
    }
    const invalid = () => setAviso(t('create.slides.image_too_big'))
    if (file.size > 5 * 1024 * 1024 || !/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return invalid()
    try {
      const buf = await file.arrayBuffer()
      const sha = await sha256Hex(buf)
      const name = imageAssetName(sha, file.type)
      if (!name) return invalid()
      if (!valid()) return
      const r = await fetch(`/api/art/${encodeURIComponent(art.id)}/assets/${encodeURIComponent(name)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data: toBase64(buf) }) })
      if (r.ok) {
        if (valid()) run(opsImageRef(target,index,name,sha))
        return
      }
      if (r.status !== 404 && r.status !== 405) { if (valid()) setAviso('HTTP '+r.status); return }
    } catch { /* sin Web Crypto se admite una imagen pequeña incrustada */ }
    if (!valid()) return
    if (file.size > LIMITS.imageB64 * .75) return invalid()
    const reader = new FileReader()
    reader.onerror = () => { if (valid()) invalid() }
    reader.onload = () => {
      if (!valid()) return
      if (!imageOk(reader.result)) return invalid()
      run(opSet(index,'image',reader.result))
    }
    reader.readAsDataURL(file)
  }

  return (
    <div class="sl-env ax-stage" data-testid="slides-env">
      <DockNote text={aviso()} />
      <ViewTools>
        <Show when={slides().length}>
          <IconBtn icon="play" tool="present" label={t('uic.present')} disabled={!slides().length} onClick={() => setPresenting(true)} />
          <ZoomMenu value={scale()} onChange={setZoom} onFit={() => setZoom(null)} />
        </Show>
      </ViewTools>
      <Dock><Show when={slides().length}>
          <IconBtn icon="text" label={t('create.slides.l_bullets')} onClick={() => add('bullets')} />
          <IconBtn icon="image" label={t('create.slides.l_image')} onClick={() => add('image')} />
          <IconBtn icon="table" label={t('create.slides.l_table')} onClick={() => add('table')} />
          <IconBtn icon="chart" label={t('create.slides.l_chart')} onClick={() => add('chart')} />
          <Popover label={t('create.slides.layout')} button={<Icon16 name="shapes" />}>
            {(close) => <>
              <p class="ax-menu-note">{t('create.slides.layout')}</p>
              <For each={LAYOUTS}>{(l) => (
                <button role="menuitemradio" aria-checked={cur()?.layout === l} onClick={() => { if (cur()) run(opsLayout(cur(), i(), l)); close() }}>{l === 'kpi' ? ta('st.l_kpi_3col') : ['timeline', 'cards', 'agenda'].includes(l) ? ta(`st.l_${l}`) : t(`create.slides.l_${l}`)}</button>
              )}</For>
            </>}
          </Popover>
      </Show></Dock>

      <Show when={cur()} fallback={<EmptyStart a={p.a} onDone={() => setSel(0)} thumb={(c) => <SlideView slide={c.slides[0]} theme={c.theme} aid="" deckTitle={c.title} n={0} total={c.slides.length} />} />}>
        <ol class="sl-strip" aria-label={t('create.slides.list')}>
          <For each={slides()}>{(s, k) => (
            <li classList={{ on: k() === i() }}>
              <button class="sl-thumb" aria-label={`${t('studio.slide')} ${k() + 1}: ${s.title}`} aria-current={k() === i()} onClick={() => setSel(k())}
                onKeyDown={(e) => {
                  if (e.altKey && ['ArrowLeft', 'ArrowUp'].includes(e.key) && k() > 0) run(opMove(k(), k() - 1), k() - 1)
                  else if (e.altKey && ['ArrowRight', 'ArrowDown'].includes(e.key) && k() < slides().length - 1) run(opMove(k(), k() + 1), k() + 1)
                }}>
                <Show when={!real()} fallback={<ThemedSlide aid={p.a.id} n={k()} rev={drawn()[k()]} slide={s} />}><SlideView slide={s} theme={theme()} aid={p.a.id} deckTitle={p.a.content.title} n={k()} total={slides().length} /></Show>
              </button>
              <span class="sl-num">{k() + 1}</span>
              <span class="sl-tools">
                <button type="button" class="ax-ib xs" title={t('studio.up')} aria-label={t('studio.up')} disabled={k() === 0} onClick={() => run(opMove(k(), k() - 1), k() - 1)}>‹</button>
                <IconBtn icon="copy" class="xs" label={t('create.slides.duplicate')} onClick={() => run(opDuplicate(slides(), k()), k() + 1)} />
                <IconBtn icon="trash" class="xs" label={t('create.slides.delete')} disabled={slides().length <= 1}
                  onClick={() => run(opDelete(slides(), k()), Math.max(0, k() < i() ? i() - 1 : i()))} />
                <button type="button" class="ax-ib xs" title={t('studio.down')} aria-label={t('studio.down')} disabled={k() === slides().length - 1} onClick={() => run(opMove(k(), k() + 1), k() + 1)}>›</button>
              </span>
            </li>
          )}</For>
          <li class="sl-add"><button class="sl-thumb add" aria-label={t('uic.add_slide')} title={t('uic.add_slide')} onClick={() => add('bullets')}><Icon16 name="plus" /></button></li>
        </ol>
        <div class="sl-stage" ref={watch}>
          <div class="sl-frame" style={{ width: `${(BASE_W * scale()) / 100}px`, '--sl-z': scale() / 100 }}>
            <Show when={!real()} fallback={<ThemedSlide aid={p.a.id} n={i()} rev={drawn()[i()]} slide={shown()} draft={shown() !== cur()} onPick={design.on() ? pick : undefined} picked={(f) => design.picks().some((x) => x.id === `${i()}/${f}`)} edit onText={onField} onFocusField={onFocusField} onItems={onItems} onImage={onImage} onLink={onLink} onValue={(k, v) => run(v === null ? (k in cur() ? opRemoveField(i(), k) : null) : opSet(i(), k, v))} />}>
              <SlideView slide={cur()} theme={theme()} aid={p.a.id} deckTitle={p.a.content.title} n={i()} total={slides().length} edit onField={onField} onFocusField={onFocusField} onItems={onItems} onImage={onImage}
                onTable={(tb) => run(opSet(i(), 'table', tb))} onChart={(c) => run(opSet(i(), 'chart', c))} />
            </Show>
          </div>
          <textarea class="sl-notes" rows="2" maxLength={LIMITS.notes} aria-label={t('create.slides.notes')} placeholder={t('create.slides.notes')}
            style={{ width: `${(BASE_W * scale()) / 100}px` }} value={cur().notes || ''} onChange={(e) => onField('notes', e.currentTarget.value)} />
        </div>
      </Show>
      <Show when={presenting()}><Portal><Presenter slides={slides()} real={real()} rev={p.a.revision} theme={theme()} aid={p.a.id} deckTitle={p.a.content.title} start={i()} onExit={() => setPresenting(false)} /></Portal></Show>
    </div>
  )
}
