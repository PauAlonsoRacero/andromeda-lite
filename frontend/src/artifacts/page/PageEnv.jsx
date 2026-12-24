import { t } from '../../stores/i18n.js'
/**
 * PageEnv.jsx — ART2-023: visor de la «página interactiva». <iframe sandbox="allow-scripts"> (origen opaco, sin red por CSP de cabecera).
 * La página solo puede pedir: redimensionarse, descargar un archivo DECLARADO y, si declara `llm: true`, una respuesta del LLM local
 * (Andromeda.complete). Todo lo media el servidor. Nada más sale del iframe.
 */
import { createEffect, createMemo, createSignal, For, on, onCleanup, onMount, Show } from 'solid-js'
import { ViewTools, IconBtn, DockNote, useEnv } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import { ta } from '../shared/art2Text.js'
import { PAGE_SANDBOX, pageUrl, validarMensajePagina, pedirDescarga, pedirComplecion } from './pagemodel.js'
import { call, at } from '../studio/studio.js'
import { pageMessage, pageEdit, pageVars, rgbHex } from '../studio/designmode.js'
import { emitRevision } from '../shared/artcollab.js'
import { forcedModel } from '../../stores/activeModel.js'

export default function PageEnv(p) {
  let frame
  const [width,setWidth] = createSignal(0)
  const [h, setH] = createSignal(480)
  const declared = () => (p.a?.content?.downloads || []).map((d) => d.name)
  // ── barra de diseño: la página se carga con los elementos numerados y los clics eligen ──
  const design = useEnv().design
  const [note, setNote] = createSignal('')
  const seen = new Map()                                                       // n → elemento, tal como estaba al elegirlo
  let waiting = null
  const url = () => pageUrl(p.a.id, p.a.revision) + (design.on() ? '&edit=true' : '')
  const tell = (m) => frame?.contentWindow?.postMessage({ andromeda: 'page-design', ...m }, '*')
  const edits = (dr) => { const vars = pageVars(p.a.content.html); return Object.entries(dr).filter(([id]) => seen.has(id)).map(([id, ch]) => pageEdit(seen.get(id), ch, vars)) }
  const target = (el) => ({ id: String(el.n), label: `<${el.tag}>`, caps: ['color', 'background', 'font', 'space'], ...(el.leaf ? { text: el.text, max: 2000 } : {}),
    values: { bold: Number(el.style['font-weight']) >= 600, align: { start: 'left', end: 'right' }[el.style['text-align']] || el.style['text-align'], color: rgbHex(el.style.color) } })
  const keep = (el) => { if (!seen.has(String(el.n))) seen.set(String(el.n), el) }
  createEffect(() => design.setAdapter({
    same: (x) => new Promise((ok) => { const end = setTimeout(() => { waiting = null; ok([x.id]) }, 800); waiting = (els) => { clearTimeout(end); waiting = null; els.forEach(keep); ok(els.map((e) => String(e.n))) }; tell({ type: 'same', n: Number(x.id) }) }),
    fonts: (g) => (g ? [...new Set([g.fonts.heading, g.fonts.body, g.fonts.mono])].map((f) => [f, f]) : []),
    save: async (dr) => { emitRevision(await call(at(p.a.id, '/design'), { base_revision: p.a.revision, edits: edits(dr) }), 'user') } }))
  createEffect(on(() => [design.on(), design.picks()], ([on_]) => { if (on_) tell({ type: 'sel', ns: design.picks().map((x) => Number(x.id)) }) }))
  let painted = false
  createEffect(on(design.draft, (dr) => {
    if (!design.on()) return
    // Al deshacer un paso se vuelve a cargar: es la única forma de quitar del dibujo lo que ya no está en el borrador.
    if (painted && design.shrunk()) { frame.src = url(); return }
    painted = design.dirty()
    tell({ type: 'paint', edits: edits(dr) })
  }))
  const rev = createMemo(() => p.a.revision)                                   // el mismo número con otro objeto no es otra revisión
  createEffect(on(rev, () => { seen.clear(); if (design.dirty() && !design.busy()) { design.reset(); setNote(ta('gen.err_conflict')) } design.pick(null) }, { defer: true }))
  const onDesign = (ev) => {
    const m = pageMessage(ev.data)
    if (!m || !design.on()) return
    if (m.type === 'pick') { keep(m.el); setNote(''); design.pick(target(seen.get(String(m.el.n))), m.add) }
    else if (m.type === 'same') waiting?.(m.els)
    else { tell({ type: 'paint', edits: edits(design.draft()) }); tell({ type: 'sel', ns: design.picks().map((x) => Number(x.id)) }) }
  }
  const onMsg = async (ev) => {
    if (!frame || ev.source !== frame.contentWindow) return                    // solo ese iframe
    onDesign(ev)
    const m = validarMensajePagina(ev.data, declared())
    if (!m) return
    if (m.type === 'resize') setH(m.height || 480)
    if (m.type === 'complete') {                                               // 15-dic: LLM local; la respuesta vuelve SOLO a ese iframe
      const reply = (x) => frame?.contentWindow?.postMessage({ andromeda: 'page-reply', id: m.id, ...x }, '*')
      try { reply({ text: (await pedirComplecion(p.a.id, m, forcedModel() || '')).text }) } catch (e) { reply({ error: String(e?.message || 'error').slice(0, 200) }) }
      return
    }
    if (m.type === 'download') {
      try {
        const blob = await pedirDescarga(p.a.id, m.name, m.text)
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url; a.download = m.name; a.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      } catch { /* el servidor la rechazó: no hay descarga */ }
    }
  }
  onMount(() => window.addEventListener('message', onMsg))
  onCleanup(() => window.removeEventListener('message', onMsg))
  return (
    <Show when={p.a.content.html} fallback={<EmptyStart a={p.a} />}>
      <ViewTools>
        <span class="ax-steps" role="group" aria-label={ta('gen.width')}>
          <For each={[['monitor', 0, 'desktop'], ['tablet', 768, 'tablet'], ['phone', 390, 'mobile']]}>{([ic, w, k]) => <IconBtn icon={ic} tool={`view-${k}`} label={ta(`st.d_${k}`)} pressed={width() === w} onClick={() => setWidth(w)} />}</For>
        </span>
        <IconBtn icon="refresh" label={t('pane.br_reload')} onClick={() => { frame.src = url() }} />
      </ViewTools>
      <DockNote text={note()} />
      <div class="page-preview" data-testid="page-env">
        <iframe ref={frame} title={p.a.title} sandbox={PAGE_SANDBOX} referrerpolicy="no-referrer" src={url()}
          style={{ width: width() ? `${width()}px` : '100%', height: `max(100%, ${h()}px)` }} />
      </div>
    </Show>
  )
}
