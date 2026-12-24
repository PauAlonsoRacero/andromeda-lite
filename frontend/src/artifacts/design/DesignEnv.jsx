/**
 * DesignEnv.jsx — Diseño (UX-011, módulo propio del tipo).
 *  - Mesas con capas (lienzo tipo Canva): herramientas (texto, rectángulo, círculo, línea, imagen), lienzo con selección,
 *    arrastrar y redimensionar, panel de propiedades y de capas, tamaños (publicación, historia, A4, presentación). El SVG
 *    lo genera el servidor a partir de las capas; aquí solo se mandan parches. Exporta a PNG, SVG y PDF desde el estudio.
 *  - Mesas de marcado (HTML/SVG antiguas): iframe aislado + selección por postMessage + propiedades.
 * Abajo: mesa ▾, vista de todas/una, seleccionar, mano, texto, nota, lápiz y formas ▾; arriba: presentar, ajustes (fondo, cuadrícula) y zoom.
 * No importa componentes de otros tipos; lo común está en ../shared/.
 */
import { createSignal, createEffect, For, Show, onCleanup, onMount } from 'solid-js'

/** Alto que ocupa la barra de abajo: «Ajustar» deja la mesa entera por encima. */
const DOCK = 84
const SWATCHES = ['#ffffff', '#111111', '#3b5bdb', '#e03131', '#2f9e44', '#f08c00', '#ae3ec9', '#f1f3f5']
const TEXT_PRESETS = [{ id: 'title', size: 96, bold: true }, { id: 'subtitle', size: 56, bold: true }, { id: 'body', size: 32, bold: false }]
/** Lienzos con marca que compone el servidor (environments/design_templates.py). */
const PRESETS = ['ig_post', 'ig_story', 'linkedin_card', 'youtube_thumb', 'poster_a4']
const ALIGNS = [['left', '⇤'], ['hcenter', '↔'], ['right', '⇥'], ['top', '⤒'], ['vcenter', '↕'], ['bottom', '⤓']]
import { t } from '../../stores/i18n.js'
import { FRAME_SANDBOX, validarMensaje, frameUrl, opEditarElemento } from '../../services/artifactfw.js'
import {
  SIZES, FONTS, FONT_CSS, newLayer, opAddLayer, opsProps, opDeleteLayer, opsReorder, opDuplicateLayer, opBackground,
  moved, resized, textAnchor, textX, imageOk, isColor, snap, noteLayers, pencilLayer, pathPointsAttr, primitives, toBoard, MAX_LAYERS, MAX_IMAGE_B64,
} from './designmodel.js'
import { Dock, ViewTools, DockNote, PillSep, IconBtn, Popover, ZoomMenu, useEnv } from '../shared/EnvLayout.jsx'
import { call, at as path } from '../studio/studio.js'
import { paintBoard, sameLayer, layerProps, colorKey } from '../studio/designmode.js'
import { emitRevision } from '../shared/artcollab.js'
import { ta } from '../shared/art2Text.js'
import EmptyStart from '../shared/EmptyStart.jsx'
import { fitZoom } from '../../services/artifactshell.js'
import Icon from '../../components/Icon.jsx'

/* ── Mesa de marcado (HTML/SVG): iframe aislado ── */
function MarkupBoard(p) {
  const [selc, setSelc] = createSignal(null)
  const [texto, setTexto] = createSignal('')
  let frame
  const onMsg = (ev) => {
    if (!frame || ev.source !== frame.contentWindow) return          // solo ese iframe
    const m = validarMensaje(ev.data)
    if (m?.type === 'select') { setSelc(m); setTexto(m.text) }
  }
  window.addEventListener('message', onMsg)
  onCleanup(() => window.removeEventListener('message', onMsg))
  return (
    <div class="studio-design">
      <iframe ref={frame} title={p.board.name} sandbox={FRAME_SANDBOX} referrerpolicy="no-referrer" src={frameUrl(p.a.id, p.board.id, p.a.revision)} width={p.board.width + 2} height={p.board.height + 2} />
      <Show when={selc()} fallback={<p class="section-sub">{t('studio.pick_element')}</p>}>
        <div class="studio-props">
          <b>&lt;{selc().tag}&gt;</b>
          <label>{t('studio.text')}<input value={texto()} onInput={(e) => setTexto(e.target.value)} /></label>
          <button class="btn btn-glass" onClick={() => p.aplicar([opEditarElemento(p.board.id, selc().path, { text: texto() })])}>{t('studio.apply')}</button>
        </div>
      </Show>
    </div>
  )
}

// Los iconos son trazos del servidor: se piden una vez, y solo si alguien va a verlos.
const [catalog, setCatalog] = createSignal(null)
let asked = false
const needCatalog = () => { if (!asked) { asked = true; call('/catalog').then(setCatalog).catch(() => { asked = false }) } }

/** Una capa pintada en SVG (mismo resultado que genera el servidor). */
function Layer(p) {
  const l = () => ({ ...p.layer, ...(p.override || {}) })
  createEffect(() => { if (l().type === 'icon') needCatalog() })
  const rot = () => (l().rotation ? `rotate(${l().rotation} ${l().x + l().w / 2} ${l().y + l().h / 2})` : undefined)
  return (
    <g transform={rot()} opacity={l().opacity ?? 1} data-layer={l().id} class="dz-layer" onPointerDown={(e) => p.onDown?.(e, 'move')}>
      <For each={primitives(l(), catalog()?.icons)}>{(x) => {
        switch (x.type) {
          case 'rect': return <rect x={x.x} y={x.y} width={x.w} height={x.h} rx={x.radius || 0} fill={x.fill || '#3b5bdb'} stroke={x.stroke || 'none'} stroke-width={x.strokeWidth || 0} />
          case 'ellipse': return <ellipse cx={x.x + x.w / 2} cy={x.y + x.h / 2} rx={x.w / 2} ry={x.h / 2} fill={x.fill || '#3b5bdb'} stroke={x.stroke || 'none'} stroke-width={x.strokeWidth || 0} />
          case 'line': return <line x1={x.x} y1={x.y} x2={x.x + x.w} y2={x.y + x.h} stroke={x.stroke || x.fill || '#111111'} stroke-width={x.strokeWidth || 4} stroke-linecap="round" />
          case 'path': if (x.closed) return <polygon points={pathPointsAttr(x)} fill={x.fill || '#3b5bdb'} stroke={x.stroke || 'none'} stroke-width={x.strokeWidth || 0} />
            return <polyline points={pathPointsAttr(x)} fill="none" stroke={x.stroke && x.stroke !== 'none' ? x.stroke : '#111111'} stroke-width={x.strokeWidth || 4} stroke-linecap="round" stroke-linejoin="round" />
          case 'image': return <image x={x.x} y={x.y} width={x.w} height={x.h} href={x.src} preserveAspectRatio="xMidYMid slice" />
          default: {
            const size = x.fontSize || 48
            return (
              <text x={textX(x)} y={x.y + size} fill={x.color || '#111111'} font-size={size} font-family={FONT_CSS[x.font || 'sans']}
                font-weight={x.fontWeight || 'normal'} text-anchor={textAnchor(x.align)}>
                <For each={String(x.text || '').split('\n')}>{(line, i) => <tspan x={textX(x)} dy={i() ? size * 1.25 : 0}>{line}</tspan>}</For>
              </text>
            )
          }
        }
      }}</For>
      {/* zona de agarre invisible del tamaño de la caja (para seleccionar texto y líneas finas) */}
      <rect x={l().x} y={l().y} width={Math.max(1, l().w)} height={Math.max(8, l().h)} fill="transparent" />
    </g>
  )
}

/* ── Mesa con capas: lienzo tipo Canva ── */
function CanvasBoard(p) {
  const design = useEnv().design
  const board = () => (design.on() ? paintBoard(p.board, design.draft(), p.b) : p.board)
  const layers = () => board().layers || []
  const [sel, setSel] = createSignal(null)                         // id de la capa
  const [drag, setDrag] = createSignal(null)                       // { id, mode, x0, y0, override }
  const [pan, setPan] = createSignal(null)                         // mano: { x0, y0, sl, st }
  const [trazo, setTrazo] = createSignal(null)                     // lápiz: [[x,y]…] en coordenadas del artboard
  const [aviso, setAviso] = createSignal('')
  let stage, svg, fileIn
  const scale = () => p.zoom / 100
  const idx = () => layers().findIndex((l) => l.id === sel())
  const cur = () => layers()[idx()]

  onMount(() => {
    // Primer pintado: zoom «ajustar» al hueco disponible.
    if (stage && p.fitOnce) p.onZoom(fitZoom(board().width, board().height, stage.clientWidth, stage.clientHeight - DOCK))
  })

  const run = (ops) => { const l = (Array.isArray(ops) ? ops : [ops]).filter(Boolean); if (l.length) return p.aplicar(l) }
  const add = (type, src) => {
    if (type === 'note') {
      const [r, tx] = noteLayers(board())
      if (layers().length + 2 > MAX_LAYERS) { setAviso(t('create.design.too_many')); return }
      run([opAddLayer(board(), p.b, r), { op: 'add', path: `/artboards/${p.b}/layers/${layers().length + 1}`, value: tx }]); setSel(tx.id); p.onTool('select'); return
    }
    const ly = newLayer(type, board(), src)
    const op = opAddLayer(board(), p.b, ly)
    if (!op) { setAviso(t('create.design.too_many')); return }
    run(op); setSel(ly.id); p.onTool('select')
  }
  let imageReader
  onCleanup(() => imageReader?.abort())
  const pickImage = file => {
    if (!file) return
    const invalid = () => setAviso(t('create.design.image_too_big'))
    if (file.size > MAX_IMAGE_B64 * .75 || !/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return invalid()
    imageReader?.abort()
    const target = board()
    const r = imageReader = new FileReader()
    r.onerror = invalid
    r.onload = () => {
      if (target !== board()) return setAviso(t('act.retry'))
      if (!imageOk(r.result)) return invalid()
      setAviso('')
      add('image',r.result)
    }
    r.readAsDataURL(file)
  }
  /** Quita el fondo de la imagen elegida: lo hace el servidor y queda como una revisión más. */
  const [cutting, setCutting] = createSignal(false)
  const cut = async () => {
    setCutting(true); setAviso('')
    try { emitRevision(await call(path(p.a.id, '/cut'), { section: board().id, layer: cur().id, base_revision: p.a.revision }), 'user') } catch (e) { setAviso(String(e.message || e)) } finally { setCutting(false) }
  }
  const props = (changes) => { if (idx() >= 0) run(opsProps(p.b, idx(), changes)) }
  // 13-dic: alinear con la página y estilos de texto rápidos
  const alignTo = (id) => {
    const l = cur(); if (!l) return
    const W = board().width, H = board().height
    const ch = { left: { x: 0 }, hcenter: { x: Math.round((W - l.w) / 2) }, right: { x: W - l.w }, top: { y: 0 }, vcenter: { y: Math.round((H - l.h) / 2) }, bottom: { y: H - l.h } }[id]
    if (ch) props(ch)
  }
  const addText = (pr) => {
    const ly = { ...newLayer('text', board()), text: t('dz.preset_' + pr.id), fontSize: pr.size, fontWeight: pr.bold ? 'bold' : 'normal' }
    ly.h = Math.round(pr.size * 1.4); ly.w = Math.min(board().width - 2 * ly.x, Math.max(ly.w, pr.size * 8))
    const op = opAddLayer(board(), p.b, ly)
    if (!op) { setAviso(t('create.design.too_many')); return }
    run(op); setSel(ly.id)
  }
  p.registerAdd?.((type, src) => (type === 'image' ? fileIn?.click() : add(type, src)))

  // Mover y redimensionar: vista previa local durante el gesto, un solo parche al soltar (con ajuste a la cuadrícula si está activa).
  const onDown = (layer, e, mode) => {
    if (design.on()) {                                               // barra de diseño: un clic elige, no mueve
      e.stopPropagation(); e.preventDefault()
      const l = p.board.layers.find((x) => x.id === layer.id), letter = ['text', 'badge'].includes(l.type)
      design.pick({ id: `${p.b}/${l.id}`, label: l.name || (['badge', 'icon'].includes(l.type) ? ta(`st.dz_${l.type}`) : t(`create.design.t_${l.type}`)), caps: ['background', ...(colorKey(l) ? ['color'] : []), ...(letter ? ['font'] : [])],
        ...(letter ? { text: l.text || '', max: 5000 } : {}), values: { bold: l.fontWeight === 'bold', align: l.align || 'left', font: l.font || 'sans' } }, e.shiftKey || e.metaKey || e.ctrlKey)
      return
    }
    if (p.tool !== 'select') return
    e.stopPropagation(); e.preventDefault()
    setSel(layer.id)
    setDrag({ id: layer.id, mode, x0: e.clientX, y0: e.clientY, override: null })
    e.currentTarget.setPointerCapture?.(e.pointerId)
  }
  const onStageDown = (e) => {
    if (design.on()) { design.pick(null); return }
    if (p.tool === 'hand') { setPan({ x0: e.clientX, y0: e.clientY, sl: stage.scrollLeft, st: stage.scrollTop }); return }
    if (p.tool === 'pencil' && svg) { e.preventDefault(); setTrazo([toBoard(e.clientX, e.clientY, svg.getBoundingClientRect(), scale())]); return }
    setSel(null)
  }
  const onMove = (e) => {
    const pn = pan()
    if (pn) { stage.scrollLeft = pn.sl - (e.clientX - pn.x0); stage.scrollTop = pn.st - (e.clientY - pn.y0); return }
    const tz = trazo()
    if (tz && svg) { setTrazo([...tz, toBoard(e.clientX, e.clientY, svg.getBoundingClientRect(), scale())]); return }
    const d = drag(); if (!d) return
    const l = layers().find((x) => x.id === d.id); if (!l) return
    const dx = e.clientX - d.x0, dy = e.clientY - d.y0
    const o = d.mode === 'move' ? moved(l, dx, dy, scale()) : resized(l, dx, dy, scale())
    setDrag({ ...d, override: d.mode === 'move' ? { x: snap(o.x, p.grid), y: snap(o.y, p.grid) } : { w: snap(o.w, p.grid) || o.w, h: snap(o.h, p.grid) || o.h } })
  }
  const onUp = () => {
    if (pan()) { setPan(null); return }
    const tz = trazo()
    if (tz) {
      setTrazo(null)
      const ly = pencilLayer(board(), tz, p.ink, Math.max(2, Math.round(4 / scale())))
      if (ly) { const op = opAddLayer(board(), p.b, ly); if (op) run(op); else setAviso(t('create.design.too_many')) }
      return
    }
    const d = drag(); setDrag(null)
    if (!d?.override) return
    const j = layers().findIndex((x) => x.id === d.id)
    if (j >= 0) run(opsProps(p.b, j, d.override))
  }
  const onKey = (e) => {
    if (design.on()) return
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target?.tagName)) return
    const k = e.key.toLowerCase()
    const tools = { v: 'select', h: 'hand', t: 'text', p: 'pencil', n: 'note', r: 'rect', o: 'ellipse', l: 'line' }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && tools[k] && idx() < 0) {
      e.preventDefault()
      if (['select', 'hand', 'pencil'].includes(tools[k])) p.onTool(tools[k]); else add(tools[k])
      return
    }
    if (idx() < 0) return
    const step = e.shiftKey ? 10 : 1
    const mv = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key]
    if (mv) { e.preventDefault(); props({ x: cur().x + mv[0], y: cur().y + mv[1] }) }
    else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); run(opDeleteLayer(p.b, idx())); setSel(null) }
    else if (e.key === 'Escape') setSel(null)
  }
  const box = () => { const l = cur(); const d = drag(); return l ? { ...l, ...(d?.id === l.id ? d.override || {} : {}) } : null }
  const bg = () => (board().background && board().background !== 'none' ? board().background : '#ffffff')

  return (
    <div class="dz" data-testid="design-canvas" data-tool={p.tool}>
      <input ref={fileIn} type="file" hidden accept="image/png,image/jpeg,image/gif,image/webp" onChange={(e) => { pickImage(e.currentTarget.files?.[0]); e.currentTarget.value = '' }} />
      <DockNote text={aviso()} />
      <div class="dz-body">
        <div class="dz-stage" ref={stage} tabindex="0" onKeyDown={onKey} onPointerDown={onStageDown}
          onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp} onPointerLeave={() => pan() && setPan(null)}>
          <svg ref={svg} class="dz-svg" viewBox={`0 0 ${board().width} ${board().height}`} width={board().width * scale()} height={board().height * scale()}
            role="img" aria-label={board().name}>
            <defs>
              <pattern id={`dzg-${p.b}`} width="24" height="24" patternUnits="userSpaceOnUse"><path d="M24 0H0V24" fill="none" stroke="rgba(0,0,0,.12)" stroke-width={1 / scale()} /></pattern>
            </defs>
            <rect x="0" y="0" width={board().width} height={board().height} fill={bg()} />
            <For each={layers()}>{(l) => (
              <Layer layer={l} override={drag()?.id === l.id ? drag()?.override : null} onDown={(e, mode) => onDown(l, e, mode)} />
            )}</For>
            <Show when={p.grid}><rect x="0" y="0" width={board().width} height={board().height} fill={`url(#dzg-${p.b})`} pointer-events="none" /></Show>
            <Show when={trazo()}>
              <polyline points={trazo().map((q) => q.join(',')).join(' ')} fill="none" stroke={p.ink} stroke-width={Math.max(2, 4 / scale())} stroke-linecap="round" stroke-linejoin="round" pointer-events="none" />
            </Show>
            <Show when={design.on()}><For each={layers().filter((l) => design.picks().some((x) => x.id === `${p.b}/${l.id}`))}>{(l) => (
              <rect class="dz-sel" x={l.x} y={l.y} width={Math.max(1, l.w)} height={Math.max(1, l.h)} fill="none" stroke-width={2 / scale()} pointer-events="none" />)}</For></Show>
            <Show when={!design.on() && box()}>
              <rect class="dz-sel" x={box().x} y={box().y} width={Math.max(1, box().w)} height={Math.max(1, box().h)}
                fill="none" stroke-width={2 / scale()} pointer-events="none" />
              <rect class="dz-handle" x={box().x + box().w - 7 / scale()} y={box().y + box().h - 7 / scale()} width={14 / scale()} height={14 / scale()}
                onPointerDown={(e) => onDown(cur(), e, 'resize')} />
            </Show>
          </svg>
        </div>
        <aside class="dz-side" hidden={design.on()} aria-label={t('create.design.props')}>
          <Show when={cur()} fallback={
            <div class="dz-props" aria-label={t('dz.page')}>
              <h4 class="dz-h u-mt0">{t('dz.page')}</h4>
              <p class="section-sub u-m0 u-mb8">{board().width} × {board().height} px</p>
              <label class="dz-wide">{t('dz.background')}<input type="color" value={bg()} onInput={(e) => run(opBackground(p.b, e.currentTarget.value))} /></label>
              <div class="dz-swatches" role="group" aria-label={t('dz.background')}>
                <For each={SWATCHES}>{(c) => <button type="button" class="dz-sw" classList={{ on: bg().toLowerCase() === c }} style={{ background: c }} title={c} aria-label={c} onClick={() => run(opBackground(p.b, c))} />}</For>
              </div>
              <h4 class="dz-h">{t('dz.add')}</h4>
              <div class="dz-presets">
                <For each={TEXT_PRESETS}>{(pr) => <button class="btn btn-glass" onClick={() => addText(pr)}>{t('dz.preset_' + pr.id)}</button>}</For>
                <button class="btn btn-glass" onClick={() => fileIn?.click()}>{t('dz.image')}</button>
              </div>
            </div>}>
            <div class="dz-props" aria-label={t('create.design.props')}>
              <div class="dz-align" role="group" aria-label={t('dz.align_page')}>
                <For each={ALIGNS}>{([id, label]) => <button class="mac-iconbtn sm" title={t('dz.al_' + id)} aria-label={t('dz.al_' + id)} onClick={() => alignTo(id)}>{label}</button>}</For>
              </div>
              <div class="dz-grid">
                <For each={['x', 'y', 'w', 'h']}>{(k) => (
                  <label>{k.toUpperCase()}<input type="number" value={Math.round(box()[k])} onChange={(e) => props({ [k]: e.currentTarget.value })} /></label>
                )}</For>
                <label>{t('create.design.rotation')}<input type="number" value={cur().rotation || 0} onChange={(e) => props({ rotation: e.currentTarget.value })} /></label>
                <label>{t('create.design.opacity')}<input type="number" step="0.1" min="0" max="1" value={cur().opacity ?? 1} onChange={(e) => props({ opacity: e.currentTarget.value })} /></label>
              </div>
              <Show when={['text', 'badge'].includes(cur().type)}>
                <label class="dz-wide">{t('create.design.text')}<textarea rows="3" value={cur().text || ''} onChange={(e) => props({ text: e.currentTarget.value })} /></label>
                <div class="dz-grid">
                  <label>{t('create.design.size')}<input type="number" value={cur().fontSize || (cur().type === 'badge' ? 24 : 48)} onChange={(e) => props({ fontSize: e.currentTarget.value })} /></label>
                  <label>{t('create.design.color')}<input type="color" value={cur().color || '#111111'} onChange={(e) => props({ color: e.currentTarget.value })} /></label>
                  <div class="dz-swatches dz-wide"><For each={SWATCHES}>{(c) => <button type="button" class="dz-sw" style={{ background: c }} aria-label={c} onClick={() => props({ color: c })} />}</For></div>
                  <label>{t('create.design.font')}
                    <select value={cur().font || 'sans'} onChange={(e) => props({ font: e.currentTarget.value })}>
                      <For each={FONTS}>{(f) => <option value={f}>{t(`create.design.f_${f}`)}</option>}</For>
                    </select>
                  </label>
                  <label>{t('create.design.align')}
                    <select value={cur().align || 'left'} onChange={(e) => props({ align: e.currentTarget.value })}>
                      <For each={['left', 'center', 'right']}>{(a) => <option value={a}>{t(`create.design.a_${a}`)}</option>}</For>
                    </select>
                  </label>
                </div>
                <label class="dz-check"><input type="checkbox" checked={cur().fontWeight === 'bold'} onChange={(e) => props({ fontWeight: e.currentTarget.checked ? 'bold' : 'normal' })} />{t('create.design.bold')}</label>
              </Show>
              <Show when={['rect', 'ellipse', 'badge'].includes(cur().type) || cur().closed}>
                <div class="dz-grid">
                  <label>{t('create.design.fill')}<input type="color" value={isColor(cur().fill) && cur().fill !== 'none' ? cur().fill : '#3b5bdb'} onChange={(e) => props({ fill: e.currentTarget.value })} /></label>
                  <div class="dz-swatches dz-wide"><For each={SWATCHES}>{(c) => <button type="button" class="dz-sw" style={{ background: c }} aria-label={c} onClick={() => props({ fill: c })} />}</For></div>
                  <label>{t('create.design.stroke')}<input type="color" value={isColor(cur().stroke) && cur().stroke !== 'none' ? cur().stroke : '#000000'} onChange={(e) => props({ stroke: e.currentTarget.value, strokeWidth: cur().strokeWidth || 2 })} /></label>
                  <label>{t('create.design.stroke_w')}<input type="number" value={cur().strokeWidth || 0} onChange={(e) => props({ strokeWidth: e.currentTarget.value })} /></label>
                  <Show when={cur().type === 'rect'}><label>{t('create.design.radius')}<input type="number" value={cur().radius || 0} onChange={(e) => props({ radius: e.currentTarget.value })} /></label></Show>
                </div>
              </Show>
              <Show when={cur().type === 'line'}>
                <div class="dz-grid">
                  <label>{t('create.design.color')}<input type="color" value={isColor(cur().stroke) && cur().stroke !== 'none' ? cur().stroke : '#111111'} onChange={(e) => props({ stroke: e.currentTarget.value })} /></label>
                  <label>{t('create.design.stroke_w')}<input type="number" value={cur().strokeWidth || 4} onChange={(e) => props({ strokeWidth: e.currentTarget.value })} /></label>
                </div>
              </Show>
              <Show when={cur().type === 'icon'}>
                <div class="dz-grid">
                  <label>{t('create.design.color')}<input type="color" value={cur().color || '#111111'} onInput={(e) => props({ color: e.currentTarget.value })} /></label>
                  <label>{t('create.design.stroke_w')}<input type="number" value={cur().strokeWidth || Math.round(Math.max(2, Math.min(cur().w, cur().h) * 0.07))} onChange={(e) => props({ strokeWidth: e.currentTarget.value })} /></label>
                </div>
              </Show>
              <Show when={cur().type === 'image'}><button class="btn btn-glass" disabled={cutting()} onClick={cut} data-testid="cut-background">{ta(cutting() ? 'st.dz_cutting' : 'st.dz_cut')}</button></Show>
              <div class="dz-actions">
                <button class="btn btn-glass" onClick={() => run(opDuplicateLayer(board(), p.b, idx()))}>{t('create.design.duplicate')}</button>
                <button class="btn btn-glass" onClick={() => { run(opDeleteLayer(p.b, idx())); setSel(null) }}>{t('create.design.delete')}</button>
              </div>
            </div>
          </Show>
          <h4 class="dz-h">{t('create.design.layers')}</h4>
          <ol class="dz-layers" aria-label={t('create.design.layers')}>
            <For each={[...layers()].map((l, j) => [l, j]).reverse()}>{([l, j]) => (
              <li classList={{ on: l.id === sel() }}>
                <button class="dz-layer-name" onClick={() => setSel(l.id)} aria-current={l.id === sel()}>{l.name || (['badge', 'icon'].includes(l.type) ? ta(`st.dz_${l.type}`) : t(`create.design.t_${l.type}`))}</button>
                <button class="mac-iconbtn sm" disabled={j === layers().length - 1} aria-label={t('create.design.forward')} onClick={() => run(opsReorder(board(), p.b, j, 1))}>↑</button>
                <button class="mac-iconbtn sm" disabled={j === 0} aria-label={t('create.design.backward')} onClick={() => run(opsReorder(board(), p.b, j, -1))}>↓</button>
              </li>
            )}</For>
          </ol>
        </aside>
      </div>
    </div>
  )
}

/** Una mesa con capas pintada entera dentro de w × h. */
function BoardSvg(p) {
  const s = () => Math.min(p.w / p.board.width, p.h / p.board.height)
  return (
    <svg viewBox={`0 0 ${p.board.width} ${p.board.height}`} width={p.board.width * s()} height={p.board.height * s()} aria-hidden="true">
      <rect width={p.board.width} height={p.board.height} fill={p.board.background && p.board.background !== 'none' ? p.board.background : '#ffffff'} />
      <For each={p.board.layers}>{(l) => <Layer layer={l} />}</For>
    </svg>
  )
}

/** Miniatura de una página (vista cuadrícula). */
function BoardThumb(p) {
  const s = () => Math.min((p.maxW || 220) / p.board.width, (p.maxH || 160) / p.board.height)
  return (
    <button type="button" class="dz-thumb" classList={{ on: p.on }} aria-current={p.on} onClick={p.onClick}>
      <Show when={Array.isArray(p.board.layers)} fallback={<span class="dz-thumb-box" style={{ width: `${p.board.width * s()}px`, height: `${p.board.height * s()}px` }}><Icon name="palette" size={20} /></span>}>
        <BoardSvg board={p.board} w={p.maxW || 220} h={p.maxH || 160} />
      </Show>
      <span>{p.board.name}</span>
    </button>
  )
}

export default function DesignEnv(p) {
  const [ab, setAb] = createSignal(0)
  const [tool, setTool] = createSignal('select')
  const [grid, setGrid] = createSignal(false)
  const [view, setView] = createSignal('single')               // single | grid
  const [zoom, setZoom] = createSignal(50)
  const [presenting, setPresenting] = createSignal(false)
  const [fitted, setFitted] = createSignal(false)
  let addLayer = null
  const design = useEnv().design
  createEffect(() => design.setAdapter({ same: (x) => sameLayer(boards(), x.id), background: (id) => `${id.split('/')[0]}/@`, fonts: () => FONTS.map((f) => [f, t(`create.design.f_${f}`)]),
    save: (dr) => p.aplicar(boards().flatMap((bd, i) => [...(dr[`${i}/@`]?.background ? [opBackground(i, dr[`${i}/@`].background)] : []),
      ...(bd.layers || []).flatMap((l, j) => (dr[`${i}/${l.id}`] ? opsProps(i, j, layerProps(l, dr[`${i}/${l.id}`])) : []))]).filter(Boolean)) }))
  const boards = () => p.a.content.artboards || []
  const b = () => Math.max(0, Math.min(ab(), boards().length - 1))
  const board = () => boards()[b()]
  const layered = () => Array.isArray(board()?.layers)
  /** Nueva mesa con capas de un tamaño (el servidor genera su SVG). */
  const addBoard = (size) => {
    const [w, h] = SIZES[size] || SIZES.post
    const ids = new Set(boards().map((x) => x.id))
    let n = boards().length + 1
    while (ids.has(`a${n}`)) n++
    const nb = { id: `a${n}`, name: t(`create.design.s_${size}`), kind: 'svg', width: w, height: h, background: '#ffffff', layers: [], source: '<svg xmlns="http://www.w3.org/2000/svg"/>' }
    const at = boards().length
    p.aplicar([{ op: 'add', path: `/artboards/${at}`, value: nb }])?.then?.(() => { setAb(at); setView('single') })
  }
  const pick = (tl, src) => { if (['select', 'hand', 'pencil'].includes(tl)) setTool(tl); else addLayer?.(tl, src) }
  /** Mesa desde una plantilla con marca: la compone el servidor con el estilo que ya lleva el diseño. */
  const addPreset = async (preset) => {
    const at = boards().length
    try { emitRevision(await call(path(p.a.id, '/canvas'), { preset }), 'user'); setAb(at); setView('single'); setFitted(false) } catch (e) { p.onErr?.(String(e.message || e)) }
  }
  const fit = () => { const st = document.querySelector('.dz-stage'); if (st && board()) setZoom(fitZoom(board().width, board().height, st.clientWidth, st.clientHeight - DOCK)) }
  const T = (name, icon, key) => <IconBtn icon={icon} label={`${t(key)} (${name})`} pressed={tool() === name} on={tool() === name} disabled={!layered() || view() === 'grid'} onClick={() => pick(name)} tool={name} />

  return (
    <div class="dz-env ax-stage" data-testid="design-env">
      <ViewTools><Show when={boards().length}>
          <IconBtn icon="play" label={t('uic.present')} disabled={!board()} onClick={() => setPresenting(true)} />
          <Popover label={t('uic.settings')} align="right" noChevron button={<Icon name="sliders" size={16} />}>
            {() => <><label class="ax-menu-row">{t('create.design.background')}
              <input type="color" disabled={!layered()} value={isColor(board()?.background) && board()?.background !== 'none' ? board().background : '#ffffff'}
                onChange={(e) => p.aplicar([opBackground(b(), e.currentTarget.value)].filter(Boolean))} />
            </label>
            <label class="ax-menu-row">{t('uic.grid')}<input type="checkbox" checked={grid()} disabled={!layered()} onChange={(e) => setGrid(e.currentTarget.checked)} /></label></>}
          </Popover>
          <ZoomMenu value={zoom()} onChange={setZoom} onFit={fit} />
      </Show></ViewTools>
      <Dock><Show when={boards().length}>
          <Popover label={t('studio.artboard')} button={<span class="ax-trunc">{board()?.name || t('studio.artboard')}</span>}>
            {(close) => <>
              <For each={boards()}>{(x, i) => <button role="menuitemradio" aria-checked={i() === b()} onClick={() => { setAb(i()); setView('single'); close() }}>{x.name}</button>}</For>
              <hr /><p class="ax-menu-note">{ta('st.cv_head')}</p>
              <For each={PRESETS}>{(k) => <button role="menuitem" data-preset={k} onClick={() => { close(); addPreset(k) }}>{ta(`st.cv_${k}`)}</button>}</For>
              <hr /><p class="ax-menu-note">{t('create.design.new_board')}</p>
              <For each={Object.keys(SIZES)}>{(sz) => <button role="menuitem" onClick={() => { addBoard(sz); close() }}>{t(`create.design.s_${sz}`)} · {SIZES[sz][0]}×{SIZES[sz][1]}</button>}</For>
            </>}
          </Popover>
          <span class="ax-seg" role="group" aria-label={t('uic.view')}>
            <IconBtn icon="grid" label={t('uic.view_all')} pressed={view() === 'grid'} on={view() === 'grid'} onClick={() => setView('grid')} />
            <IconBtn icon="square" label={t('uic.view_one')} pressed={view() === 'single'} on={view() === 'single'} onClick={() => setView('single')} />
          </span>
          <PillSep />
          {T('select', 'cursor', 'uic.t_select')}
          {T('hand', 'hand', 'uic.t_hand')}
          {T('text', 'text', 'create.design.t_text')}
          {T('note', 'note', 'uic.t_note')}
          {T('pencil', 'pencil', 'uic.t_pencil')}
          <Popover label={t('create.design.toolbar')} button={<Icon name="shapes" size={16} />}>
            {(close) => <For each={['rect', 'ellipse', 'line', 'image']}>{(k) => <button role="menuitem" disabled={!layered()} onClick={() => { pick(k); close() }}>{t(`create.design.t_${k}`)}</button>}</For>}
          </Popover>
          <Popover label={ta('st.dz_icon')} button={<Icon name="sparkle" size={16} />}>
            {(close) => { needCatalog(); return <>
              <button role="menuitem" disabled={!layered()} onClick={() => { pick('badge'); close() }}>{ta('st.dz_badge')}</button><hr />
              <div class="dz-icons"><For each={Object.entries(catalog()?.icons || {})}>{([name, strokes]) => (
                <button type="button" disabled={!layered()} title={name} aria-label={`${ta('st.dz_icon')}: ${name}`} onClick={() => { pick('icon', name); close() }}>
                  <svg viewBox="0 0 1000 1000" width="20" height="20" aria-hidden="true"><For each={strokes}>{(pts) => <polyline points={pts.join(' ')} fill="none" stroke="currentColor" stroke-width="75" stroke-linecap="round" stroke-linejoin="round" />}</For></svg>
                </button>)}</For></div></> }}
          </Popover>
      </Show></Dock>
      <Show when={boards().length} fallback={
        <EmptyStart a={p.a} thumb={(c) => <BoardSvg board={c.artboards[0]} w={210} h={130} />} action={t('uic.add_board')} onAction={() => addBoard('post')} />}>
        <Show when={view() === 'single'} fallback={
          <div class="dz-grid-view">
            <For each={boards()}>{(x, i) => <BoardThumb board={x} on={i() === b()} onClick={() => { setAb(i()); setView('single') }} />}</For>
            <button type="button" class="dz-thumb add" onClick={() => addBoard('post')}><Icon name="plus" size={20} /><span>{t('uic.add_board')}</span></button>
          </div>
        }>
          <Show when={board()}>
            <Show when={layered()} fallback={<MarkupBoard a={p.a} board={board()} aplicar={p.aplicar} />}>
              <CanvasBoard a={p.a} b={b()} board={board()} aplicar={p.aplicar} tool={tool()} onTool={setTool} grid={grid()} zoom={zoom()}
                onZoom={(z) => { setZoom(z); setFitted(true) }} fitOnce={!fitted()} ink="#111111" registerAdd={(f) => { addLayer = f }} />
            </Show>
          </Show>
        </Show>
      </Show>
      <Show when={presenting() && board()}>
        <div class="sl-present" role="dialog" aria-modal="true" aria-label={t('uic.present')} tabindex="-1" ref={(el) => queueMicrotask(() => el.focus())}
          onKeyDown={(e) => { if (e.key === 'Escape') setPresenting(false); else if (e.key === 'ArrowRight') setAb(Math.min(boards().length - 1, b() + 1)); else if (e.key === 'ArrowLeft') setAb(Math.max(0, b() - 1)) }}
          onClick={() => setPresenting(false)}>
          <div class="dz-present"><BoardThumb board={board()} maxW={window.innerWidth * 0.9} maxH={window.innerHeight * 0.82} /></div>
          <span class="sl-present-hint">{b() + 1} / {boards().length} · {t('uic.esc')}</span>
        </div>
      </Show>
    </div>
  )
}
