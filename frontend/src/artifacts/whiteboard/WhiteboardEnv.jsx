/**
 * WhiteboardEnv.jsx — Pizarra: lienzo infinito con notas, formas (rectángulo, elipse, rombo), texto y conectores con flecha y etiqueta.
 * Herramientas en la barra de abajo (V seleccionar, H mano, N nota, R rectángulo, O elipse, D rombo, T texto, C conector), colores,
 * zoom con Cmd/Ctrl + rueda o el menú (Ajustar), desplazamiento con rueda, mano, espacio + arrastrar o arrastrando el fondo.
 * Doble clic edita el texto de una nota o la etiqueta de un conector; Supr/Retroceso borra; Cmd/Ctrl + D duplica.
 * Guarda con el mismo esquema del backend (kinds/board.py: nodes, edges, groups) mediante parches; nada sale de la máquina.
 * Módulo propio del tipo: lo común está en ../shared/.
 */
import { createSignal, createMemo, For, Show, onCleanup, onMount } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { Dock, ViewTools, PillSep, IconBtn, Popover, ZoomMenu } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import { ta } from '../shared/art2Text.js'
import Icon from '../../components/Icon.jsx'
import { edgePoint, route, middle, skin, inkOn } from './boardmodel.js'
import '../../styles/whiteboard.css'

const COLORS = ['#fff3bf', '#d0ebff', '#d3f9d8', '#ffe3e3', '#e5dbff', '#ffffff']
const SIZES = { note: [180, 110], rect: [170, 90], ellipse: [160, 100], diamond: [150, 110], text: [200, 40] }
const TOOLS = [['select', 'cursor', 'V'], ['hand', 'hand', 'H'], ['note', 'note', 'N'], ['rect', 'square', 'R'], ['ellipse', 'circle', 'O'], ['diamond', 'diamond', 'D'], ['text', 'text', 'T'], ['connect', 'link', 'C']]
const KEY = Object.fromEntries(TOOLS.map(([id, , k]) => [k.toLowerCase(), id]))

const nextId = (items, prefix) => prefix + (1 + Math.max(0, ...items.map((x) => parseInt(String(x.id).replace(/\D/g, ''), 10) || 0)))
export default function WhiteboardEnv(p) {
  const nodes = () => p.a.content.nodes || []
  const edges = () => p.a.content.edges || []
  const byId = createMemo(() => Object.fromEntries(nodes().map((n) => [n.id, n])))
  const [tool, setTool] = createSignal('select')
  const [sel, setSel] = createSignal(null)            // {kind:'node'|'edge', id}
  const [cam, setCam] = createSignal({ x: 40, y: 40, z: 1 })
  const [drag, setDrag] = createSignal(null)          // mover / redimensionar / desplazar / conectar
  const [editing, setEditing] = createSignal(null)    // {kind, id, text}
  const [spaceDown, setSpaceDown] = createSignal(false)
  const [lastColor, setLastColor] = createSignal(COLORS[0])
  let stage

  const save = (ops) => p.aplicar(ops)
  const toWorld = (e) => { const r = stage.getBoundingClientRect(); const c = cam(); return [(e.clientX - r.left - c.x) / c.z, (e.clientY - r.top - c.y) / c.z] }
  const live = (n) => { const d = drag(); return d && d.id === n.id && (d.mode === 'move' || d.mode === 'resize') ? { ...n, ...d.box } : n }
  const nodeIndex = (id) => nodes().findIndex((n) => n.id === id)
  const edgeIndex = (id) => edges().findIndex((e) => e.id === id)

  const create = async (kind, x, y) => {
    const [w, h] = SIZES[kind]
    const id = nextId(nodes(), 'n')
    const node = { id, kind: kind === 'note' ? 'note' : kind === 'text' ? 'text' : 'shape', text: '', x: Math.round(x - w / 2), y: Math.round(y - h / 2), w, h }
    if (node.kind === 'shape') node.shape = kind
    if (node.kind !== 'text') node.color = kind === 'note' ? lastColor() : '#ffffff'
    await save([{ op: 'add', path: '/nodes/-', value: node }])
    setSel({ kind: 'node', id }); setEditing({ kind: 'node', id, text: '' }); setTool('select')
  }

  const removeSelected = async () => {
    const s = sel(); if (!s) return
    if (s.kind === 'edge') { const i = edgeIndex(s.id); if (i >= 0) await save([{ op: 'remove', path: `/edges/${i}` }]) }
    else {
      const ni = nodeIndex(s.id); if (ni < 0) return
      const ops = edges().map((e, i) => [e, i]).filter(([e]) => e.from === s.id || e.to === s.id).map(([, i]) => i).sort((a, b) => b - a).map((i) => ({ op: 'remove', path: `/edges/${i}` }))
      await save([...ops, { op: 'remove', path: `/nodes/${ni}` }])
    }
    setSel(null)
  }

  const duplicate = async () => {
    const s = sel(); if (s?.kind !== 'node') return
    const n = byId()[s.id]; if (!n) return
    const id = nextId(nodes(), 'n')
    await save([{ op: 'add', path: '/nodes/-', value: { ...n, id, x: n.x + 24, y: n.y + 24 } }]); setSel({ kind: 'node', id })
  }

  const setColor = async (c) => {
    setLastColor(c)
    const s = sel(); if (s?.kind !== 'node') return
    const i = nodeIndex(s.id); if (i >= 0) await save([{ op: 'add', path: `/nodes/${i}/color`, value: c }])
  }

  const commitText = async () => {
    const ed = editing(); if (!ed) return
    setEditing(null)
    if (ed.kind === 'node') {
      const i = nodeIndex(ed.id); if (i < 0) return
      const n = nodes()[i]
      if (!ed.text.trim() && !n.text && n.kind === 'text') { await save([{ op: 'remove', path: `/nodes/${i}` }]); setSel(null); return }
      if (ed.text !== n.text) await save([{ op: 'set', path: `/nodes/${i}/text`, value: ed.text.slice(0, 2000) }])
    } else {
      const i = edgeIndex(ed.id); if (i >= 0 && ed.text !== (edges()[i].label || '')) await save([{ op: 'set', path: `/edges/${i}/label`, value: ed.text.slice(0, 80) }])
    }
  }

  const fit = () => {
    const ns = nodes(); if (!ns.length || !stage) { setCam({ x: 40, y: 40, z: 1 }); return }
    const x0 = Math.min(...ns.map((n) => n.x)), y0 = Math.min(...ns.map((n) => n.y))
    const x1 = Math.max(...ns.map((n) => n.x + n.w)), y1 = Math.max(...ns.map((n) => n.y + n.h))
    const r = stage.getBoundingClientRect()
    const z = Math.max(0.25, Math.min(2, Math.min((r.width - 120) / (x1 - x0 || 1), (r.height - 160) / (y1 - y0 || 1))))
    setCam({ z, x: (r.width - (x1 - x0) * z) / 2 - x0 * z, y: (r.height - (y1 - y0) * z) / 2 - y0 * z + 20 })
  }
  const zoomAt = (nz, px, py) => setCam((c) => { const z = Math.max(0.25, Math.min(3, nz)); return { z, x: px - ((px - c.x) * z) / c.z, y: py - ((py - c.y) * z) / c.z } })
  const setZoomPct = (pct) => { const r = stage.getBoundingClientRect(); zoomAt(pct / 100, r.width / 2, r.height / 2) }

  // ── puntero ──
  const onStageDown = (e) => {
    if (e.button !== 0 && e.button !== 1) return
    if (editing()) commitText()
    const [wx, wy] = toWorld(e)
    if (['note', 'rect', 'ellipse', 'diamond', 'text'].includes(tool())) { create(tool(), wx, wy); return }
    setSel(null)
    setDrag({ mode: 'pan', sx: e.clientX, sy: e.clientY, cam: cam() })
    e.currentTarget.setPointerCapture?.(e.pointerId)
  }
  const onNodeDown = (e, n) => {
    if (e.button !== 0) return
    e.stopPropagation()
    if (editing()?.id !== n.id && editing()) commitText()
    if (tool() === 'hand' || spaceDown()) { onStageDown(e); return }
    const [wx, wy] = toWorld(e)
    if (tool() === 'connect') { setDrag({ mode: 'connect', from: n.id, x: wx, y: wy }); stage.setPointerCapture?.(e.pointerId); return }
    setSel({ kind: 'node', id: n.id })
    setDrag({ mode: 'move', id: n.id, ox: wx - n.x, oy: wy - n.y, box: { x: n.x, y: n.y }, moved: false })
    stage.setPointerCapture?.(e.pointerId)
  }
  const onResizeDown = (e, n) => {
    e.stopPropagation()
    setDrag({ mode: 'resize', id: n.id, sx: e.clientX, sy: e.clientY, box: { w: n.w, h: n.h }, w0: n.w, h0: n.h })
    stage.setPointerCapture?.(e.pointerId)
  }
  const onMove = (e) => {
    const d = drag(); if (!d) return
    if (d.mode === 'pan') { setCam({ ...d.cam, x: d.cam.x + e.clientX - d.sx, y: d.cam.y + e.clientY - d.sy }); return }
    const [wx, wy] = toWorld(e)
    if (d.mode === 'move') setDrag({ ...d, box: { x: Math.round(wx - d.ox), y: Math.round(wy - d.oy) }, moved: true })
    else if (d.mode === 'resize') { const z = cam().z; setDrag({ ...d, box: { w: Math.max(40, Math.round(d.w0 + (e.clientX - d.sx) / z)), h: Math.max(30, Math.round(d.h0 + (e.clientY - d.sy) / z)) } }) }
    else if (d.mode === 'connect') setDrag({ ...d, x: wx, y: wy })
  }
  const onUp = async (e) => {
    const d = drag(); setDrag(null); if (!d) return
    if (d.mode === 'move' && d.moved) { const i = nodeIndex(d.id); if (i >= 0) await save([{ op: 'set', path: `/nodes/${i}/x`, value: d.box.x }, { op: 'set', path: `/nodes/${i}/y`, value: d.box.y }]) }
    if (d.mode === 'resize') { const i = nodeIndex(d.id); if (i >= 0) await save([{ op: 'set', path: `/nodes/${i}/w`, value: d.box.w }, { op: 'set', path: `/nodes/${i}/h`, value: d.box.h }]) }
    if (d.mode === 'connect') {
      const [wx, wy] = toWorld(e)
      const target = [...nodes()].reverse().find((n) => wx >= n.x && wx <= n.x + n.w && wy >= n.y && wy <= n.y + n.h)
      if (target && target.id !== d.from && !edges().some((x) => x.from === d.from && x.to === target.id)) {
        const id = nextId(edges(), 'e')
        await save([{ op: 'add', path: '/edges/-', value: { id, from: d.from, to: target.id, label: '' } }]); setSel({ kind: 'edge', id })
      }
    }
  }
  const onWheel = (e) => {
    e.preventDefault()
    const r = stage.getBoundingClientRect()
    if (e.ctrlKey || e.metaKey) zoomAt(cam().z * Math.exp(-e.deltaY * 0.0025), e.clientX - r.left, e.clientY - r.top)
    else setCam((c) => ({ ...c, x: c.x - e.deltaX, y: c.y - e.deltaY }))
  }

  // ── teclado ──
  const onKey = (e) => {
    if (editing() || /INPUT|TEXTAREA|SELECT/.test(e.target?.tagName || '') || e.target?.isContentEditable || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '')) return
    if (!stage?.isConnected) return
    if (e.key === ' ') { setSpaceDown(true); return }
    if ((e.key === 'Delete' || e.key === 'Backspace') && sel()) { e.preventDefault(); removeSelected(); return }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicate(); return }
    if (e.key === 'Escape') { setSel(null); setTool('select'); return }
    if (e.key === 'Enter' && sel()?.kind === 'node') { const n = byId()[sel().id]; if (n) setEditing({ kind: 'node', id: n.id, text: n.text || '' }); return }
    if (!e.metaKey && !e.ctrlKey && !e.altKey && KEY[e.key.toLowerCase()]) setTool(KEY[e.key.toLowerCase()])
  }
  const onKeyUp = (e) => { if (e.key === ' ') setSpaceDown(false) }
  onMount(() => {
    window.addEventListener('keydown', onKey); window.addEventListener('keyup', onKeyUp)
    stage.addEventListener('wheel', onWheel, { passive: false })
    if (nodes().length) requestAnimationFrame(fit)
  })
  onCleanup(() => { window.removeEventListener('keydown', onKey); window.removeEventListener('keyup', onKeyUp); stage?.removeEventListener('wheel', onWheel) })

  const edgeGeom = (e) => {
    const a = byId()[e.from], b = byId()[e.to]; if (!a || !b) return null
    const pts = route(e, live(a), live(b))
    const [mx, my] = middle(pts)
    return { pts: pts.map((q) => q.join(',')).join(' '), mx, my }
  }
  const look = createMemo(() => skin(p.a.content.theme))
  /** Recoloca las notas sin solapes y traza los conectores: lo calcula el servidor con el mismo motor que al crear. */
  const arrange = async (layout, direction) => { await save([{ op: 'arrange', layout, ...(direction ? { direction } : {}) }]); requestAnimationFrame(fit) }
  const selNode = () => (sel()?.kind === 'node' ? byId()[sel().id] : null)
  const cursor = () => (drag()?.mode === 'pan' ? 'grabbing' : tool() === 'hand' || spaceDown() ? 'grab' : tool() === 'select' ? 'default' : 'crosshair')

  return (
    <div class="wb" data-testid="whiteboard-env">
      <ViewTools><ZoomMenu value={Math.round(cam().z * 100)} onChange={setZoomPct} onFit={fit} /></ViewTools>
      <Dock>
          <For each={TOOLS}>{([id, icon, k]) => <IconBtn icon={icon} tool={id} label={`${t('wb.tool_' + id)} (${k})`} on={tool() === id} pressed={tool() === id} onClick={() => setTool(id)} />}</For>
          <PillSep />
          <div class="wb-colors" role="group" aria-label={t('wb.color')}>
            <For each={COLORS}>{(c) => <button type="button" class="wb-swatch" classList={{ on: (selNode()?.color || lastColor()) === c }} style={{ background: c }} title={c} aria-label={`${t('wb.color')} ${c}`} onClick={() => setColor(c)} />}</For>
          </div>
          <Show when={nodes().length > 1}><Popover label={ta('st.wb_arrange')} button={<Icon name="grid" size={16} />}>
            {(close) => <For each={[['flujo', 'right', 'st.wb_flow'], ['flujo', 'down', 'st.wb_flow_down'], ['columnas', '', 'st.wb_columns'], ['mapa', '', 'st.wb_map']]}>{([l, d, k]) => (
              <button role="menuitem" onClick={() => { close(); arrange(l, d) }}>{ta(k)}</button>)}</For>}
          </Popover></Show>
          <Show when={sel()}>
            <PillSep />
            <Show when={sel().kind === 'node'}><IconBtn icon="copy" label={`${t('wb.duplicate')} (⌘D)`} onClick={duplicate} /></Show>
            <IconBtn icon="trash" label={`${t('wb.delete')} (⌫)`} onClick={removeSelected} />
          </Show>
      </Dock>

      <div ref={stage} class="wb-stage" style={{ cursor: cursor(), '--wb-dot': `${20 * cam().z}px`, 'background-position': `${cam().x}px ${cam().y}px`, ...(look() ? { 'background-color': look().background, '--bg-1': look().background, '--text-1': look().text, '--text-2': look().line, '--text-3': look().line } : {}) }}
        onPointerDown={onStageDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => setDrag(null)}>
        <div class="wb-world" style={{ transform: `translate(${cam().x}px, ${cam().y}px) scale(${cam().z})` }}>
          <svg class="wb-edges" width="1" height="1" overflow="visible">
            <defs><marker id="wb-ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="currentColor" /></marker></defs>
            <For each={edges()}>{(e) => { const g = () => edgeGeom(e); return (
              <Show when={g()}>
                <g class="wb-edge" classList={{ sel: sel()?.kind === 'edge' && sel().id === e.id }}>
                  <polyline class="wb-edge-hit" points={g().pts}
                    onPointerDown={(ev) => { ev.stopPropagation(); setSel({ kind: 'edge', id: e.id }) }}
                    onDblClick={(ev) => { ev.stopPropagation(); setEditing({ kind: 'edge', id: e.id, text: e.label || '' }) }} />
                  <polyline points={g().pts} marker-end="url(#wb-ah)" />
                  <Show when={e.label && !(editing()?.kind === 'edge' && editing().id === e.id)}>
                    <text x={g().mx} y={g().my - 6} text-anchor="middle" class="wb-edge-label">{e.label}</text>
                  </Show>
                </g>
              </Show>) }}</For>
            <Show when={drag()?.mode === 'connect'}>{(() => { const a = byId()[drag().from]; if (!a) return null; const [x1, y1] = edgePoint(a, drag().x, drag().y); return <line class="wb-edge-ghost" x1={x1} y1={y1} x2={drag().x} y2={drag().y} marker-end="url(#wb-ah)" /> })()}</Show>
          </svg>

          <For each={nodes()}>{(n0) => { const n = () => live(n0); const isSel = () => sel()?.kind === 'node' && sel().id === n0.id; return (
            <div class="wb-node" classList={{ sel: isSel(), [`k-${n0.kind}`]: true, [`s-${n0.shape || 'rect'}`]: n0.kind === 'shape', dragging: drag()?.id === n0.id }}
              style={{ left: `${n().x}px`, top: `${n().y}px`, width: `${n().w}px`, height: `${n().h}px`, '--wb-fill': n().color || (n().kind === 'text' ? 'transparent' : n().kind === 'note' ? '#fff3bf' : '#e7f5ff'), ...(n().kind === 'text' && !n().color ? {} : { color: inkOn(n().color || (n().kind === 'note' ? '#fff3bf' : '#e7f5ff'), look()) }) }}
              data-node={n0.id} onPointerDown={(e) => onNodeDown(e, n0)}
              onDblClick={(e) => { e.stopPropagation(); setSel({ kind: 'node', id: n0.id }); setEditing({ kind: 'node', id: n0.id, text: n0.text || '' }) }}>
              <Show when={n0.kind === 'shape' && n0.shape === 'diamond'}>
                <svg class="wb-diamond" viewBox="0 0 100 100" preserveAspectRatio="none"><polygon points="50,1 99,50 50,99 1,50" /></svg>
              </Show>
              <Show when={editing()?.kind === 'node' && editing().id === n0.id} fallback={<div class="wb-text">{n0.text || <span class="wb-ph">{t('wb.placeholder')}</span>}</div>}>
                <textarea class="wb-edit" value={editing().text} ref={(el) => requestAnimationFrame(() => { el.focus(); el.select() })}
                  onPointerDown={(e) => e.stopPropagation()} onInput={(e) => setEditing({ ...editing(), text: e.currentTarget.value })}
                  onKeyDown={(e) => {
                    e.stopPropagation()
                    if (e.key === 'Escape') { e.preventDefault(); if (n0.kind === 'text' && !n0.text && !editing().text.trim()) commitText(); else setEditing(null) }
                    else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey || (n0.kind === 'text' && !e.shiftKey))) { e.preventDefault(); commitText() }
                  }}
                  onBlur={commitText} maxLength={2000} />
              </Show>
              <Show when={isSel() && !editing()}><span class="wb-handle" onPointerDown={(e) => onResizeDown(e, n0)} /></Show>
            </div>) }}</For>

          <Show when={editing()?.kind === 'edge'}>{(() => { const e = edges().find((x) => x.id === editing().id); const g = e && edgeGeom(e); return g ? (
            <input class="wb-edge-edit" style={{ left: `${g.mx - 70}px`, top: `${g.my - 16}px` }} value={editing().text} maxLength={80}
              ref={(el) => requestAnimationFrame(() => el.focus())} onPointerDown={(ev) => ev.stopPropagation()}
              onInput={(ev) => setEditing({ ...editing(), text: ev.currentTarget.value })}
              onKeyDown={(ev) => { ev.stopPropagation(); if (ev.key === 'Enter') commitText(); if (ev.key === 'Escape') setEditing(null) }} onBlur={commitText} />) : null })()}</Show>
        </div>
      </div>
      <Show when={!nodes().length && tool() === 'select'}><EmptyStart a={p.a} onDone={() => requestAnimationFrame(fit)} /></Show>
    </div>
  )
}
