/**
 * DesignBar.jsx — la barra de diseño: con ella abierta, un clic elige y no escribe. Texto, color, letra, tamaño, peso, alineación y espacio, para lo
 * elegido o para todo lo que es igual. Se ve al momento y se guarda todo junto como una revisión. No llama al modelo.
 * El entorno pone `d.setAdapter({same(target), save(borrador), byRole, fonts, background})` y llama a `d.pick(target, sumar)`.
 */
import { createResource, createSignal, For, Show } from 'solid-js'
import { ta } from '../shared/art2Text.js'
import { IconBtn, Popover, PillSep } from '../shared/parts.jsx'
import { ask } from '../../services/dialog.js'
import { call, at } from './studio.js'
import { merge, count, swatchList, inGuide } from './designmode.js'
import './studio.css'

/** Estado de la barra, uno por entorno abierto. */
export function createDesignMode() {
  const [on, setOn] = createSignal(false)
  const [picks, setPicks] = createSignal([])              // [{id, label, caps, values, text?}]
  const [draft, setDraft] = createSignal({})
  const [steps, setSteps] = createSignal([])
  const [all, setAll] = createSignal(false)
  const [adapter, setAdapter] = createSignal(null)
  const [busy, setBusy] = createSignal(false)
  const reset = () => { setDraft({}); setSteps([]) }
  const close = () => { setOn(false); setPicks([]); setAll(false); reset() }
  const pick = (x, add) => setPicks(!x ? [] : !add ? [x] : picks().some((k) => k.id === x.id) ? picks().filter((k) => k.id !== x.id) : [...picks(), x])
  const change = async (ch) => {
    if (!picks().length) return
    const ad = adapter()
    let ids = picks().map((x) => x.id)
    if (all() && ch.text === undefined) ids = [...new Set((await Promise.all(picks().map((x) => ad.same(x)))).flat())]
    if (ch.background !== undefined && ad.background) ids = [...new Set(ids.map(ad.background))]
    setSteps([...steps().slice(-49), draft()])
    setDraft(merge(draft(), ids, ch))
  }
  const [shrunk, setShrunk] = createSignal(false)            // el último cambio del borrador fue quitar algo
  const back = () => { const s = steps(); if (s.length) { setShrunk(true); setDraft(s.at(-1)); setSteps(s.slice(0, -1)); setShrunk(false) } }
  const save = async () => {
    if (busy() || !count(draft())) return false
    setBusy(true)
    try { if (await adapter().save(draft()) === false) return false; setPicks([]); reset(); return true } finally { setBusy(false) }
  }
  /** Con cambios sin guardar se pregunta antes de cerrar. */
  const toggle = async () => { if (!on()) setOn(true); else if (!count(draft()) || await ask(ta('st.dm_leave'))) close() }
  return { on, toggle, close, picks, pick, draft, change, back, steps, all, setAll, adapter, setAdapter, shrunk, busy, save, reset, dirty: () => count(draft()) > 0 }
}

/** Colores de la guía y, al final, uno libre. */
function Colors(p) {
  return (
    <div class="dm-colors" role="group" aria-label={p.label}>
      <For each={p.list}>{(s) => <button type="button" role="menuitem" class="dz-sw" style={{ background: s.hex }} title={s.role ? ta(`st.r_${s.role.startsWith('chart') ? 'chart' : s.role}`) + ' · ' + s.hex : s.hex} aria-label={s.role ? ta(`st.r_${s.role.startsWith('chart') ? 'chart' : s.role}`) + ' ' + s.hex : s.hex} onClick={() => p.onPick(s.value)} />}</For>
      <label class="dm-free" title={ta('st.dm_free')}><input type="color" aria-label={ta('st.dm_free')} onChange={(e) => p.onPick(e.currentTarget.value)} /></label>
    </div>
  )
}

export default function DesignBar(p) {
  const d = p.d
  const [err, setErr] = createSignal('')
  const [guide] = createResource(() => [p.a.id, p.a.revision], ([id]) => call(at(id, '/guide')).catch(() => null))
  const list = () => swatchList(guide.latest, d.adapter()?.byRole)
  const cur = () => d.picks()[0]
  const has = (k) => d.picks().some((x) => x.caps.includes(k))
  const mine = () => d.draft()[cur()?.id] || {}
  const v = (k) => mine()[k] ?? cur()?.values?.[k]
  const off = () => Object.values(d.draft()).some((c) => !inGuide(c.color, list()) || !inGuide(c.background, list()))
  const go = async () => { setErr(''); try { await d.save() } catch (e) { setErr(e.status === 409 ? ta('gen.err_conflict') : String(e.message || e)) } }
  const Align = (q) => <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d={{ left: 'M4 6h16M4 12h10M4 18h13', center: 'M4 6h16M7 12h10M5.5 18h13', right: 'M4 6h16M10 12h10M7 18h13' }[q.k]} /></svg>
  return (
    <div class="dm" data-testid="design-bar">
      <Show when={err() || off()}><p class="ax-toast" role={err() ? 'alert' : 'status'}>{err() || ta('st.dm_off')}</p></Show>
      <Show when={d.picks().length === 1 && cur().text !== undefined}>
        <textarea class="dm-text" rows="1" maxLength={cur().max || 2000} aria-label={ta('st.dm_text')} value={v('text') ?? cur().text} onChange={(e) => d.change({ text: e.currentTarget.value.replace(/\s*\n\s*/g, ' ') })}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); e.currentTarget.blur() } }} />
      </Show>
      <div class="ax-bar dm-bar" role="toolbar" aria-label={ta('st.dm')}>
        <Show when={d.picks().length} fallback={<span class="dm-hint">{ta('st.dm_hint')}</span>}>
          <span class="dm-what">{d.picks().length > 1 ? ta('st.dm_n', { n: d.picks().length }) : cur().label}</span>
          <Show when={has('color')}><Popover label={ta('st.dm_color')} noChevron button={<span class="dm-ink">A</span>}>{(close) => <Colors label={ta('st.dm_color')} list={list()} onPick={(c) => { d.change({ color: c }); close() }} />}</Popover></Show>
          <Show when={has('background')}><Popover label={ta('st.dm_bg')} noChevron button={<span class="dm-fill" />}>{(close) => <Colors label={ta('st.dm_bg')} list={list()} onPick={(c) => { d.change({ background: c }); close() }} />}</Popover></Show>
          <Show when={has('font')}>
            <select class="dm-font" aria-label={ta('st.dm_font')} value={v('font') || ''} onChange={(e) => e.currentTarget.value && d.change({ font: e.currentTarget.value })}>
              <option value="">{ta('st.dm_font')}</option>
              <For each={d.adapter()?.fonts?.(guide.latest) || []}>{([id, name]) => <option value={id}>{name}</option>}</For>
            </select>
            <button type="button" class="ax-ib" title={ta('st.dm_smaller')} aria-label={ta('st.dm_smaller')} onClick={() => d.change({ scale: 1 / 1.1 })}><small>A</small></button>
            <button type="button" class="ax-ib" title={ta('st.dm_bigger')} aria-label={ta('st.dm_bigger')} onClick={() => d.change({ scale: 1.1 })}><span class="dm-big">A</span></button>
            <IconBtn icon="bold" label={ta('st.dm_bold')} pressed={!!v('bold')} on={!!v('bold')} onClick={() => d.change({ bold: !v('bold') })} />
            <For each={['left', 'center', 'right']}>{(k) => <button type="button" class="ax-ib" classList={{ on: v('align') === k }} title={ta(`st.dm_${k}`)} aria-label={ta(`st.dm_${k}`)} aria-pressed={v('align') === k} onClick={() => d.change({ align: k })}><Align k={k} /></button>}</For>
          </Show>
          <Show when={has('space')}>
            <button type="button" class="ax-ib" title={ta('st.dm_tight')} aria-label={ta('st.dm_tight')} onClick={() => d.change({ space: 1 / 1.25 })}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M5 10h14M5 14h14M12 2v4m-2-2 2 2 2-2M12 22v-4m-2 2 2-2 2 2" /></svg></button>
            <button type="button" class="ax-ib" title={ta('st.dm_loose')} aria-label={ta('st.dm_loose')} onClick={() => d.change({ space: 1.25 })}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M5 4h14M5 20h14M12 7v10m-3-7 3-3 3 3m-6 4 3 3 3-3" /></svg></button>
          </Show>
          <button type="button" class="ax-btn dm-all" classList={{ on: d.all() }} aria-pressed={d.all()} onClick={() => d.setAll(!d.all())}>{ta('st.dm_all')}</button>
        </Show>
        <PillSep />
        <IconBtn icon="undo" label={ta('st.dm_back')} disabled={!d.steps().length} onClick={d.back} />
        <button type="button" class="ax-btn" onClick={d.toggle}>{ta(d.dirty() ? 'st.dm_discard' : 'st.dm_close')}</button>
        <button type="button" class="ax-btn main" disabled={!d.dirty() || d.busy()} onClick={go} data-testid="design-save">{ta('st.dm_save')}</button>
      </div>
    </div>
  )
}
