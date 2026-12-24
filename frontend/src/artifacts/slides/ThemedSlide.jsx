/**
 * ThemedSlide.jsx — una diapositiva con tema, tal como sale en el PowerPoint y el PDF: el dibujo lo hace el servidor con la misma geometría que
 * el archivo. En el lienzo, cada zona se pulsa y se escribe encima, en su sitio y con su letra; tablas, cifras, pasos y gráficos se escriben
 * como texto, una línea por elemento.
 * Con la barra de diseño (`onPick`) un clic elige la zona en vez de escribir, y `draft` dice que `slide` lleva cambios sin guardar.
 * props: aid, n, rev, slide, edit, draft, onPick(zona, sumar), picked(campo), onText(campo, valor), onItems(campo, texto, máx, largo), onValue(campo, valor), onFocusField, onImage, imageSrc
 */
import { createEffect, createResource, createSignal, For, on, onCleanup, Show } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { ta } from '../shared/art2Text.js'
import { slideUrl, call, at, kpisToText, textToKpis, stepsToText, textToSteps, cardsToText, textToCards, tableToText, textToTable } from '../studio/studio.js'
import '../studio/studio.css'
import { LIMITS, itemsToLines, chartFromText, chartToText } from './slidemodel.js'

const FONT = { serif: 'Georgia, serif', sans: 'var(--font-ui, sans-serif)', mono: 'Menlo, monospace' }
const HINT = { kpis: 'st.sl_kpis', steps: 'st.sl_steps', cards: 'st.sl_cards', table: 'st.sl_table', bullets: 'st.sl_lines', left: 'st.sl_lines', right: 'st.sl_lines' }
/** Campos que puede llevar cada diseño: los vacíos no se dibujan, pero se tienen que poder escribir. */
const EMPTY = { title: ['title', 'subtitle'], section: ['title', 'subtitle'], bullets: ['title', 'bullets'], two_columns: ['title', 'left_title', 'left', 'right_title', 'right'], quote: ['quote', 'author'], image: ['title', 'bullets'],
  table: ['title', 'table'], chart: ['title', 'chart', 'bullets'], kpi: ['title', 'kpis'], timeline: ['title', 'steps'], cards: ['title', 'cards'], agenda: ['title', 'bullets'] }

export default function ThemedSlide(p) {
  // Con cambios sin guardar lo dibuja el servidor igual que lo guardado, pero sin guardar nada.
  let wait
  const [live] = createResource(() => p.draft && [p.aid, p.n, JSON.stringify(p.slide)], ([id, n, s]) => new Promise((ok) => { clearTimeout(wait); wait = setTimeout(() => ok(call(at(id, '/slide'), { n, slide: JSON.parse(s) }).catch(() => null)), 90) }))
  onCleanup(() => clearTimeout(wait))
  const src = () => (p.draft && live.latest ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(live.latest.svg)}` : slideUrl(p.aid, p.n, p.rev))
  const [open, setOpen] = createSignal(null)
  const [zones] = createResource(() => p.edit && [p.aid, p.n, p.rev], ([id, n, rev]) => call(`${at(id, '/slide')}?n=${n}&rev=${rev}&fields=true`).then((d) => d.fields).catch(() => []))
  createEffect(on(() => [p.aid, p.n], () => setOpen(null), { defer: true }))
  /** De qué hoja o panel salen los números: elegirlo los ata, y al cambiar allí cambian aquí. */
  const linkable = () => p.edit && p.onLink && ['chart', 'table'].includes(p.slide.layout)
  const [src2, { refetch }] = createResource(() => linkable() && [p.aid, p.slide.id], ([id]) => call(at(id, '/links')).catch(() => ({ links: [], sources: [] })))
  const linked = () => { const x = src2()?.links.find((k) => k.target === p.slide.id); return x ? `${x.source}|${x.ref}` : '' }
  const known = () => (p.draft && live.latest?.fields) || zones.latest || []
  const missing = () => (EMPTY[p.slide.layout] || []).filter((f) => zones() && !known().some((z) => z.field === f))
  const value = (f) => {
    const s = p.slide
    if (f === 'kpis') return kpisToText(s.kpis)
    if (f === 'steps') return stepsToText(s.steps)
    if (f === 'cards') return cardsToText(s.cards)
    if (f === 'table') return tableToText(s.table)
    if (f === 'chart') return chartToText(s.chart)
    return Array.isArray(s[f]) || ['bullets', 'left', 'right'].includes(f) ? itemsToLines(s[f]) : s[f] || ''
  }
  const save = (f, v) => {
    if (v === value(f)) return
    if (f === 'kpis') { const k = textToKpis(v); p.onValue(f, k.length ? k : null) }
    else if (f === 'steps') { const k = textToSteps(v); p.onValue(f, k.length ? k : null) }
    else if (f === 'cards') { const k = textToCards(v, p.slide.cards); p.onValue(f, k.length ? k : null) }
    else if (f === 'table') { const k = textToTable(v); p.onValue(f, k.header.length ? k : null) }
    else if (f === 'chart') { const k = chartFromText(v, p.slide.chart?.kind, p.slide.chart?.series?.[0]?.name); if (k.categories.length || !v.trim()) p.onValue(f, k.categories.length ? k : null) }
    else if (['bullets', 'left', 'right'].includes(f)) p.onItems(f, v, f === 'bullets' ? LIMITS.bullets : LIMITS.column, f === 'bullets' ? LIMITS.bullet : LIMITS.columnItem)
    else p.onText(f, v.replace(/\s*\n\s*/g, ' '))
  }
  const start = (z) => { setOpen(z); p.onFocusField?.(z.field, value(z.field)) }
  const plain = (f) => ['title', 'subtitle', 'left_title', 'right_title', 'quote', 'author'].includes(f)
  // Un gráfico con varias series no cabe en «etiqueta, valor»: se cambia pidiéndoselo a Andromeda, para no perder las demás.
  const locked = (f) => f === 'chart' && (p.slide.chart?.series?.length || 0) > 1
  return (
    <div class="sl-real" classList={{ 'sl-real-edit': !!p.edit }} data-layout={p.slide.layout}>
      <img src={src()} alt={p.edit ? '' : p.slide.title || ''} draggable={false} />
      <Show when={p.edit}>
        <For each={known()}>{(z) => (
          <button type="button" class="sl-zone" classList={{ 'dm-zone': !!p.onPick, picked: !!p.picked?.(z.field) }} aria-pressed={p.onPick ? !!p.picked?.(z.field) : undefined} data-field={z.field} disabled={p.onPick ? ['chart', 'table'].includes(z.field) : locked(z.field)} hidden={open()?.field === z.field && plain(z.field)}
            style={{ left: `${z.box[0]}%`, top: `${z.box[1]}%`, width: `${z.box[2]}%`, height: `${z.box[3]}%` }} onClick={(e) => (p.onPick ? p.onPick(z, e.shiftKey || e.metaKey || e.ctrlKey) : start(z))}><span class="sr-only">{ta('st.sl_edit', { what: ta(`st.fld_${z.field}`) })}: {value(z.field)}</span></button>
        )}</For>
        <Show when={open()} keyed>{(z) => (
          <div class="sl-write" classList={{ plain: plain(z.field) && !!z.box, col: !plain(z.field) || !z.box }}
            style={z.box ? { left: `${Math.min(z.box[0], 60)}%`, top: `${Math.min(z.box[1], 70)}%`, width: `${Math.max(z.box[2], plain(z.field) ? 20 : 36)}%` } : { left: '8%', top: '40%', width: '60%' }}>
            <Show when={!plain(z.field)}><small id="sl-hint">{HINT[z.field] ? ta(HINT[z.field]) : t('uic.chart_data')}</small></Show>
            <textarea aria-label={ta(`st.fld_${z.field}`)} aria-describedby={plain(z.field) ? undefined : 'sl-hint'} data-field={z.field}
              ref={(el) => queueMicrotask(() => { el.focus(); if (plain(z.field)) el.select(); el.style.height = 'auto'; el.style.height = `${el.scrollHeight}px` })}
              rows={plain(z.field) ? 1 : 6} maxLength={plain(z.field) ? LIMITS[z.field] || 80 : 2000}
              style={plain(z.field) && z.size ? { 'font-size': `${z.size}cqw`, 'font-family': FONT[z.font], 'font-weight': z.bold ? 700 : 400, 'text-align': z.align, color: z.color, background: z.background, 'min-height': z.box ? `${z.box[3] * 9 / 16}cqw` : undefined } : undefined}
              value={value(z.field)} onInput={(e) => { e.currentTarget.style.height = 'auto'; e.currentTarget.style.height = `${e.currentTarget.scrollHeight}px` }}
              onKeyDown={(e) => {
                e.stopPropagation()
                if (e.key === 'Escape') { e.currentTarget.value = value(z.field); e.currentTarget.blur() }
                else if (e.key === 'Enter' && !e.isComposing && (plain(z.field) ? !e.shiftKey : e.metaKey || e.ctrlKey)) { e.preventDefault(); e.currentTarget.blur() }
              }}
              onBlur={(e) => { const v = e.currentTarget.value; setOpen(null); save(z.field, v) }} />
          </div>
        )}</Show>
        <Show when={!p.onPick && (missing().length || p.slide.layout === 'image' || ['chart', 'table'].includes(p.slide.layout))}>
          <div class="sl-real-add">
            <For each={missing()}>{(f) => <button type="button" class="ax-btn" onClick={() => start({ field: f })}>+ {ta(`st.fld_${f}`)}</button>}</For>
            <Show when={p.slide.layout === 'image'}><label class="ax-btn">{t('create.slides.pick_image')}<input type="file" accept="image/png,image/jpeg,image/gif,image/webp" hidden onChange={(e) => p.onImage(e.currentTarget.files?.[0])} /></label></Show>
            <Show when={linkable() && src2()?.sources.length}><select class="st-in" aria-label={ta('st.link')} title={ta('st.link_hint')} value={linked()} onChange={(e) => p.onLink(p.slide.id ?? p.n, e.currentTarget.value).then(refetch)} data-testid="slide-link">
              <option value="">{ta('st.link_none')}</option>
              <For each={src2().sources}>{(x) => <option value={`${x.source}|${x.ref}`}>{x.label}</option>}</For></select></Show>
            <Show when={p.slide.layout === 'chart' && p.slide.chart}><select class="st-in" aria-label={t('uic.chart_kind')} value={p.slide.chart.kind || 'bar'} onChange={(e) => p.onValue('chart', { ...p.slide.chart, kind: e.currentTarget.value })}>
              <For each={['bar', 'line', 'pie', 'waterfall']}>{(k) => <option value={k}>{t(`uic.w_${k}`)}</option>}</For></select></Show>
          </div>
        </Show>
      </Show>
    </div>
  )
}
