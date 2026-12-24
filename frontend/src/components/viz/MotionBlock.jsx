/**
 * MotionBlock.jsx — reproductor de las animaciones declarativas (```motion, 1.2).
 *  · La escena se calcula en viz/motion.js; aquí solo se pinta en un lienzo y se ponen los controles.
 *  · No arranca sola. En pausa, al terminar, fuera de la vista o con la ventana oculta no queda ningún temporizador.
 *  · Mientras el modelo escribe se pinta a 30 fps como mucho, para no quitarle tiempo a la respuesta.
 */
import { For, Show, createEffect, createSignal, on, onCleanup, onMount } from 'solid-js'
import ItemMenu from '../ItemMenu.jsx'
import { toast } from '../Toaster.jsx'
import { chatState } from '../../stores/chat.js'
import { activateViz, releaseViz } from '../../stores/viz.js'
import { niceScale, fmt } from '../../services/chartspec.js'
import { exportBackground, savePng } from '../../services/vizsave.js'
import { W, H, defaults, frame, makeClock, markerAt, parseMotion, projection } from '../../viz/motion.js'
import { CONCEPTS } from '../../viz/concepts.js'
import { vt, vtc } from '../../viz/vizText.js'
import '../../styles/viz.css'

const SPEEDS = [0.25, 0.5, 1, 2, 4]
const EXPORT_FRAMES = 150, EXPORT_FPS = 15

/** El bloque tal como llega en la respuesta. Si la escena no es válida se ve `props.fallback` (código normal). */
export default function MotionBlock(props) {
  const r = parseMotion(props.content, CONCEPTS)
  return r.ok ? <Player scene={r.scene} /> : props.fallback
}

function Player(props) {
  const scene = props.scene, clock = makeClock(scene)
  let el, canvas, menuBtn, raf = 0, painted = 0, visible = true, dragging = null
  const [values, setValues] = createSignal(defaults(scene))
  const [now, setNow] = createSignal(0)
  const [playing, setPlaying] = createSignal(false)
  const [fresh, setFresh] = createSignal(true)               // sin tocar: se enseña un instante representativo, no el lienzo vacío del segundo 0
  const [rate, setRate] = createSignal(1)
  const [menu, setMenu] = createSignal(false)
  const [busy, setBusy] = createSignal(false)
  const instant = () => (fresh() ? scene.duration * 0.6 : now())

  function colors() {
    const cs = getComputedStyle(canvas), v = (n) => cs.getPropertyValue(n).trim()
    return { ink: v('--text-1') || cs.color, soft: v('--text-3') || cs.color, grid: v('--hairline') || cs.color, bg: exportBackground(), series: [0, 1, 2, 3, 4, 5].map(i => v(`--ch-${i}`)), font: cs.fontFamily }
  }
  function paint(ctx, scale, t, c, background) {
    const p = projection(scene)
    ctx.setTransform(scale, 0, 0, scale, 0, 0)
    ctx.clearRect(0, 0, W, H)
    if (background) { ctx.fillStyle = c.bg; ctx.fillRect(0, 0, W, H) }
    if (scene.axes) {
      ctx.font = `11px ${c.font}`; ctx.lineWidth = 1
      const [bx, by, bw, bh] = p.box
      for (const v of niceScale(p.y0, p.y1, 5).ticks) if (v >= p.y0 && v <= p.y1) { const y = p.Y(v); ctx.strokeStyle = c.grid; ctx.beginPath(); ctx.moveTo(bx, y); ctx.lineTo(bx + bw, y); ctx.stroke(); ctx.fillStyle = c.soft; ctx.textAlign = 'right'; ctx.fillText(fmt(v), bx - 6, y + 4) }
      for (const v of niceScale(p.x0, p.x1, 7).ticks) if (v >= p.x0 && v <= p.x1) { ctx.fillStyle = c.soft; ctx.textAlign = 'center'; ctx.fillText(fmt(v), p.X(v), by + bh + 15) }
      ctx.fillText(vtc(scene.axes.xLabel), bx + bw / 2, H - 5)
      ctx.textAlign = 'left'; ctx.fillText(vtc(scene.axes.yLabel), 4, by - 5)
      ctx.save(); ctx.beginPath(); ctx.rect(...p.box); ctx.clip()
    }
    for (const d of frame(scene, values(), t)) {
      const col = d.color < 0 ? c.ink : c.series[d.color]
      ctx.globalAlpha = d.alpha; ctx.fillStyle = ctx.strokeStyle = col; ctx.lineWidth = d.w || 1; ctx.setLineDash(d.dash ? [6, 5] : [])
      ctx.beginPath()
      if (d.k === 'text') { ctx.font = `${d.size}px ${c.font}`; ctx.textAlign = d.align; ctx.fillText(vtc(d.text), d.x, d.y) }
      else if (d.k === 'path') { let up = true; for (const q of d.pts) { if (!q) up = true; else if (up) { ctx.moveTo(q[0], q[1]); up = false } else ctx.lineTo(q[0], q[1]) } ctx.stroke() }
      else if (d.k === 'line' || d.k === 'arrow') {
        ctx.moveTo(d.x1, d.y1); ctx.lineTo(d.x2, d.y2); ctx.stroke()
        if (d.k === 'arrow') { const a = Math.atan2(d.y2 - d.y1, d.x2 - d.x1), s = 5 + 2 * d.w; ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(d.x2, d.y2); for (const k of [-0.45, 0.45]) ctx.lineTo(d.x2 - s * Math.cos(a + k), d.y2 - s * Math.sin(a + k)); ctx.fill() }
      } else { if (d.k === 'circle') ctx.arc(d.x, d.y, d.r, 0, 2 * Math.PI); else ctx.rect(d.x, d.y, d.rw, d.rh); d.fill ? ctx.fill() : ctx.stroke() }
    }
    ctx.globalAlpha = 1; ctx.setLineDash([])
    if (scene.axes) ctx.restore()
  }
  let theme = null
  function draw() {
    const scale = Math.min(3, Math.max(1, (canvas.clientWidth || W) / W * (window.devicePixelRatio || 1)))
    const w = Math.round(W * scale)
    if (canvas.width !== w) { canvas.width = w; canvas.height = Math.round(H * scale) }
    paint(canvas.getContext('2d'), scale, instant(), theme ||= colors(), false)
  }

  function loop(ts) {
    raf = 0
    if (!clock.playing || !visible || document.hidden) return
    if (!chatState.isStreaming || ts - painted >= 32) { painted = ts; clock.tick(ts); setNow(clock.t) }
    setPlaying(clock.playing)
    wake()
  }
  const wake = () => { if (!raf && clock.playing && visible && !document.hidden) raf = requestAnimationFrame(loop) }
  const play = () => { clock.play(); setFresh(false); setNow(clock.t); setPlaying(true); activateViz(ctl); wake() }
  const pause = () => { clock.pause(); setPlaying(false) }
  const seek = (t) => { clock.seek(t); setFresh(false); setNow(clock.t) }
  const setParam = (id, v) => { const p = scene.params.find(x => x.id === id); setValues(o => ({ ...o, [id]: Math.min(p.max, Math.max(p.min, v)) })) }

  // ── Arrastrar elementos: mueve los mismos controles que las barras de abajo ──
  const draggable = scene.nodes.some(n => n.drag)
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [(e.clientX - r.left) * W / r.width, (e.clientY - r.top) * H / r.height] }
  function down(e) {
    if (!draggable) return
    const [x, y] = at(e)
    const hit = frame(scene, values(), instant()).filter(d => scene.nodes[d.node].drag && d.x !== undefined).map(d => ({ d, dist: Math.hypot(d.x - x, d.y - y) })).sort((a, b) => a.dist - b.dist)[0]
    if (!hit || hit.dist > Math.max(24, hit.d.r || 0)) return
    dragging = scene.nodes[hit.d.node].drag
    canvas.setPointerCapture(e.pointerId); e.preventDefault()
  }
  function move(e) {
    if (!dragging) return
    const [x, y] = at(e), p = projection(scene)
    if (dragging.x) setParam(dragging.x, p.ix(x))
    if (dragging.y) setParam(dragging.y, p.iy(y))
  }

  async function save(kind) {
    setMenu(false); setBusy(true)
    try {
      const c = document.createElement('canvas'), k = kind === 'png' ? 2 : 1, theme = colors(), ctx = c.getContext('2d')
      c.width = W * k; c.height = H * k
// toDataURL y no toBlob: el navegador deja toBlob para cuando está ocioso y, con el fondo animado, tardaba más de un segundo por fotograma.
      const shot = (t) => { paint(ctx, k, t, theme, true); return Uint8Array.from(atob(c.toDataURL('image/png').split(',')[1]), x => x.charCodeAt(0)) }
      const title = vtc(scene.title) || 'animacion'
      if (kind === 'png') await savePng(shot(instant()), title)
      else {
        const { makeApng } = await import('../../viz/apng.js')
        const fps = Math.max(1, Math.min(EXPORT_FPS, Math.floor(EXPORT_FRAMES / scene.duration))), n = Math.max(2, Math.ceil(scene.duration * fps)), all = []
        for (let i = 0; i < n; i++) { all.push(shot(i / fps)); if (i % 5 === 4) await new Promise(ok => setTimeout(ok)) }      // deja respirar a la ventana
        await savePng(makeApng(all, fps, scene.loop), title)
      }
      toast.success(vt('viz.saved'))
    } catch (e) { toast.error(e.message || String(e)) } finally { setBusy(false) }
  }

  const ctl = {
    labels: () => [],
    run({ cmd }) {
      if (cmd === 'play') play()
      else if (cmd === 'pause') pause()
      else if (cmd === 'next') { pause(); clock.next(); seek(clock.t) }
      else if (cmd === 'restart') { seek(0); play() }
      else return false
      return true
    },
  }
  onMount(() => {
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; if (visible) { clock.seek(clock.t); wake() } })
    io.observe(el)
    const vis = () => { if (!document.hidden) { clock.seek(clock.t); wake() } }
    document.addEventListener('visibilitychange', vis)
    const ro = new ResizeObserver(draw); ro.observe(canvas)
    const mo = new MutationObserver(() => { theme = null; draw() }); mo.observe(document.body, { attributes: true, attributeFilter: ['class', 'data-theme'] })
    createEffect(on([instant, values, () => vt('viz.play')], draw))
    onCleanup(() => { io.disconnect(); ro.disconnect(); mo.disconnect(); document.removeEventListener('visibilitychange', vis); cancelAnimationFrame(raf); releaseViz(ctl) })
  })
  const caption = () => markerAt(scene, instant())
  const secs = (v) => v.toFixed(1)

  return (
    <figure class="chart-block viz viz-motion" ref={el} onPointerDown={() => activateViz(ctl)} onFocusIn={() => activateViz(ctl)}>
      <Show when={scene.title}><figcaption class="chart-title">{vtc(scene.title)}</figcaption></Show>
      <canvas ref={canvas} class="viz-canvas" classList={{ 'viz-drag': draggable }} role="img"
        aria-label={[vtc(scene.title), ...scene.params.map(p => `${vtc(p.label)} ${fmt(values()[p.id])}${p.unit ? ' ' + p.unit : ''}`)].filter(Boolean).join('. ')}
        onPointerDown={down} onPointerMove={move} onPointerUp={() => { dragging = null }} onPointerCancel={() => { dragging = null }} />
      <button ref={menuBtn} class="viz-more" disabled={busy()} aria-haspopup="menu" aria-expanded={menu()} aria-label={vt('viz.actions')} title={vt('viz.actions')} onClick={() => setMenu(!menu())}>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="3" cy="8" r="1.4" /><circle cx="8" cy="8" r="1.4" /><circle cx="13" cy="8" r="1.4" /></svg>
      </button>
      <Show when={menu()}><ItemMenu anchor={menuBtn} items={[{ id: 'png', label: vt('viz.save_frame') }, { id: 'apng', label: vt('viz.save_anim') }]} onPick={save} onClose={() => setMenu(false)} /></Show>
      <p class="viz-note viz-caption" aria-live="polite">{busy() ? vt('viz.saving') : caption()}</p>
      <div class="viz-player">
        <button class="viz-play" aria-label={vt(playing() ? 'viz.pause' : 'viz.play')} title={vt(playing() ? 'viz.pause' : 'viz.play')} onClick={() => (playing() ? pause() : play())}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d={playing() ? 'M4 3h3v10H4zM9 3h3v10H9z' : 'M4 2.5v11l9-5.5z'} /></svg>
        </button>
        <input type="range" min="0" max={scene.duration} step="0.05" value={now()} aria-label={vt('viz.time')} aria-valuetext={`${secs(now())} s`} onInput={e => { pause(); seek(+e.currentTarget.value) }} />
        <span class="viz-time">{secs(now())} / {secs(scene.duration)} s</span>
        <select aria-label={vt('viz.speed')} value={rate()} onChange={e => { const r = +e.currentTarget.value; clock.speed(r); setRate(r) }}>
          <For each={SPEEDS}>{s => <option value={s}>{s}×</option>}</For>
        </select>
      </div>
      <Show when={scene.params.length}>
        <div class="viz-params">
          <For each={scene.params}>{p => (
            <label><span>{vtc(p.label)}</span>
              <input type="range" min={p.min} max={p.max} step={p.step} value={values()[p.id]} onInput={e => setParam(p.id, +e.currentTarget.value)} />
              <output>{fmt(values()[p.id])}{p.unit ? ` ${p.unit}` : ''}</output></label>)}
          </For>
        </div>
      </Show>
    </figure>
  )
}
