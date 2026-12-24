/**
 * motion.js — animaciones declarativas del chat (bloque ```motion, 1.2). Aquí se valida la escena y se calcula cada fotograma como una lista
 * de trazos; el componente solo los pinta. Mismo instante y mismos controles = misma lista, así que se puede probar y exportar sin pantalla.
 *
 *   { title?, duration, loop?, params?: [{ id, label?, min, max, step?, value, unit? }], axes?: { x:[a,b], y:[a,b], xLabel?, yLabel? },
 *     nodes: [{ type:'circle'|'rect'|'line'|'arrow'|'text'|'curve', …números o fórmulas («=A*sin(t)»), color?:0-5, repeat?:n, drag?:{x?:param,y?:param} }],
 *     markers?: [{ t, text }] }
 *   o bien { concept: 'fourier', params?: { armonicos: 5 }, title? }
 * Las coordenadas son las de `axes` (y hacia arriba) o 0-100 × 0-56; con `axes`, el radio de un círculo va en píxeles. Variables de las fórmulas: t, i (repetición), x (curvas) y los controles.
 */
import { compile, ExprError } from './expr.js'

export const W = 640, H = 360
export const LIMITS = { chars: 20000, nodes: 60, drawn: 2000, params: 6, markers: 12, duration: 120, samples: 240, repeat: 400 }
const M = { l: 44, r: 16, t: 16, b: 36 }
const PROPS = {
  circle: { x: null, y: null, r: 2 }, rect: { x: null, y: null, w: null, h: null }, line: { x1: null, y1: null, x2: null, y2: null },
  arrow: { x1: null, y1: null, x2: null, y2: null }, text: { x: null, y: null, size: 13, value: NaN }, curve: { y: null, from: NaN, to: NaN },
}
const txt = (s, n) => String(s ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, n)
const num = (v) => typeof v === 'number' && Number.isFinite(v)
const need = (ok, msg) => { if (!ok) throw new ExprError(msg) }

function range(a, name) {
  need(Array.isArray(a) && a.length === 2 && a.every(num) && a[0] < a[1], `eje ${name} no válido`)
  return [a[0], a[1]]
}

/** → { ok, scene } o { ok:false, error }. `concepts`: catálogo (viz/concepts.js), inyectado para no cargarlo si no hace falta. */
export function parseMotion(raw, concepts = {}) {
  try {
    if (typeof raw === 'string') {
      need(raw.length <= LIMITS.chars, 'demasiado grande')
      try { raw = JSON.parse(raw) } catch { throw new ExprError('JSON no válido') }
    }
    need(raw && typeof raw === 'object' && !Array.isArray(raw), 'se esperaba un objeto')
    if (raw.concept !== undefined) {
      need(typeof raw.concept === 'string' && Object.hasOwn(concepts, raw.concept), `concepto desconocido «${txt(raw.concept, 40)}»`)
      const base = concepts[raw.concept], given = raw.params && typeof raw.params === 'object' ? raw.params : {}
      raw = { ...base, title: raw.title || base.title, params: base.params.map(p => num(given[p.id]) ? { ...p, value: Math.min(p.max, Math.max(p.min, given[p.id])) } : p) }
    }
    return { ok: true, scene: build(raw) }
  } catch (e) {
    if (e instanceof ExprError) return { ok: false, error: e.message }
    throw e
  }
}

function build(raw) {
  need(num(raw.duration) && raw.duration > 0 && raw.duration <= LIMITS.duration, 'duración no válida')
  const list = raw.params ?? []
  need(Array.isArray(list) && list.length <= LIMITS.params, 'demasiados controles')
  const params = list.map(p => {
    need(p && /^[a-zA-Z]\w{0,15}$/.test(p.id) && !['t', 'x', 'i', 'e', 'pi'].includes(p.id), 'control con nombre no válido')
    need([p.min, p.max, p.value].every(num) && p.min < p.max && p.value >= p.min && p.value <= p.max, `control «${p.id}» fuera de rango`)
    return { id: p.id, label: txt(p.label || p.id, 40), min: p.min, max: p.max, value: p.value, step: num(p.step) && p.step > 0 ? p.step : (p.max - p.min) / 100, unit: txt(p.unit, 12) }
  })
  need(new Set(params.map(p => p.id)).size === params.length, 'controles repetidos')
  const ids = params.map(p => p.id)
  const axes = raw.axes ? { x: range(raw.axes.x, 'x'), y: range(raw.axes.y, 'y'), xLabel: txt(raw.axes.xLabel, 40), yLabel: txt(raw.axes.yLabel, 40) } : null
  need(Array.isArray(raw.nodes) && raw.nodes.length && raw.nodes.length <= LIMITS.nodes, 'la escena necesita entre 1 y 60 elementos')
  let drawn = 0
  const nodes = raw.nodes.map((n, k) => {
    need(n && Object.hasOwn(PROPS, n.type), `elemento ${k + 1}: tipo desconocido`)
    const repeat = n.repeat ?? 1
    need(Number.isInteger(repeat) && repeat >= 1 && repeat <= LIMITS.repeat, `elemento ${k + 1}: repetición no válida`)
    drawn += repeat
    const vars = new Set(['t', 'i', ...ids, ...(n.type === 'curve' ? ['x'] : [])])
    const value = (v, where) => {
      if (num(v)) return () => v
      need(typeof v === 'string' && v.startsWith('='), `elemento ${k + 1}: «${where}» debe ser un número o una fórmula`)
      try { return compile(v.slice(1), vars) } catch (e) { throw new ExprError(`elemento ${k + 1}, ${where}: ${e.message}`) }
    }
    const f = {}
    for (const [p, def] of Object.entries(PROPS[n.type])) {
      if (n[p] === undefined || n[p] === null) { need(def !== null, `elemento ${k + 1}: falta «${p}»`); if (!Number.isNaN(def)) f[p] = () => def }
      else f[p] = value(n[p], p)
    }
    f.opacity = value(n.opacity ?? 1, 'opacity')
    if (n.show !== undefined) f.show = value(n.show, 'show')
    const drag = {}
    for (const eje of ['x', 'y']) if (n.drag?.[eje] !== undefined) { need(ids.includes(n.drag[eje]), `elemento ${k + 1}: arrastra un control que no existe`); drag[eje] = n.drag[eje] }
    const color = n.color ?? 0
    need(Number.isInteger(color) && color >= -1 && color <= 5, `elemento ${k + 1}: color de 0 a 5`)
    return { type: n.type, f, repeat, color, text: txt(n.text, 80), fill: n.fill !== false, dash: !!n.dash, width: num(n.width) ? Math.min(8, Math.max(0.5, n.width)) : 2,
      digits: Number.isInteger(n.digits) ? Math.min(6, Math.max(0, n.digits)) : 2, align: ['left', 'center', 'right'].includes(n.align) ? n.align : 'left', ...(Object.keys(drag).length ? { drag } : {}) }
  })
  need(drawn <= LIMITS.drawn, `la escena dibuja más de ${LIMITS.drawn} elementos`)
  const markers = (raw.markers ?? []).slice(0, LIMITS.markers).filter(m => num(m?.t) && m.t >= 0 && m.t <= raw.duration).map(m => ({ t: m.t, text: txt(m.text, 120) })).sort((a, b) => a.t - b.t)
  return { title: txt(raw.title, 120), duration: raw.duration, loop: !!raw.loop, params, axes, nodes, markers }
}

export const defaults = (scene) => Object.fromEntries(scene.params.map(p => [p.id, p.value]))

/** Conversión entre coordenadas de la escena y píxeles del lienzo de W×H. */
export function projection(scene) {
  const [x0, x1] = scene.axes?.x ?? [0, 100], [y0, y1] = scene.axes?.y ?? [0, 56]
  const m = scene.axes ? M : { l: 0, r: 0, t: 0, b: 0 }
  const kx = (W - m.l - m.r) / (x1 - x0), ky = (H - m.t - m.b) / (y1 - y0)
  return { X: (v) => m.l + (v - x0) * kx, Y: (v) => H - m.b - (v - y0) * ky, ix: (p) => x0 + (p - m.l) / kx, iy: (p) => y0 + (H - m.b - p) / ky,
    kx, ky, x0, x1, y0, y1, box: [m.l, m.t, W - m.l - m.r, H - m.t - m.b] }
}

const R = (v) => Math.round(v * 100) / 100

/** Trazos de un instante: [{ k:'circle'|'rect'|'line'|'arrow'|'text'|'path', … en píxeles, node }]. Lo que no da un número no se dibuja. */
export function frame(scene, values, t) {
  const p = projection(scene), out = []
  scene.nodes.forEach((n, ni) => {
    for (let i = 0; i < n.repeat; i++) {
      const v = { ...values, t, i }
      if (n.f.show && !n.f.show(v)) continue
      const base = { color: n.color, alpha: R(Math.min(1, Math.max(0, n.f.opacity(v)))), node: ni }
      if (!base.alpha) continue
      const g = (k) => n.f[k](v)
      let d
      if (n.type === 'circle') d = { k: 'circle', x: p.X(g('x')), y: p.Y(g('y')), r: Math.max(0, g('r')) * (scene.axes ? 1 : Math.min(p.kx, p.ky)), fill: n.fill, w: n.width }
      else if (n.type === 'rect') {
        const [x, y, w, h] = [g('x'), g('y'), g('w'), g('h')]
        d = { k: 'rect', x: p.X(Math.min(x, x + w)), y: p.Y(Math.max(y, y + h)), rw: Math.abs(w * p.kx), rh: Math.abs(h * p.ky), fill: n.fill, w: n.width }
      } else if (n.type === 'line' || n.type === 'arrow') d = { k: n.type, x1: p.X(g('x1')), y1: p.Y(g('y1')), x2: p.X(g('x2')), y2: p.Y(g('y2')), w: n.width, dash: n.dash }
      else if (n.type === 'text') {
        const val = n.f.value ? g('value') : null
        if (val !== null && !Number.isFinite(val)) continue
        d = { k: 'text', x: p.X(g('x')), y: p.Y(g('y')), size: Math.min(40, Math.max(8, g('size'))), align: n.align, text: val === null ? n.text : `${n.text}${n.text ? ' ' : ''}${+val.toFixed(n.digits)}` }
      } else {
        const a = n.f.from ? g('from') : p.x0, b = n.f.to ? g('to') : p.x1, pts = []
        if (!(Number.isFinite(a) && Number.isFinite(b) && b > a)) continue
        for (let s = 0; s <= LIMITS.samples; s++) {
          const x = a + (b - a) * s / LIMITS.samples, y = n.f.y({ ...v, x })
          pts.push(Number.isFinite(y) && Math.abs(y) < 1e9 ? [R(p.X(x)), R(p.Y(y))] : null)      // null corta el trazo (asíntotas)
        }
        d = { k: 'path', pts, w: n.width, dash: n.dash }
      }
      let bien = true
      for (const k in d) if (typeof d[k] === 'number') { if (!Number.isFinite(d[k])) bien = false; else d[k] = R(d[k]) }
      if (bien) out.push({ ...base, ...d })
    }
  })
  return out
}

/**
 * Reloj de la animación. No sabe de pantallas: recibe marcas de tiempo y dice si hace falta pintar.
 * El tiempo avanza con el reloj real (perder fotogramas no la ralentiza) y se para sola al llegar al final: en reposo no queda ningún temporizador.
 */
export function makeClock(scene) {
  let t = 0, last = null, playing = false, rate = 1
  return {
    get t() { return t }, get playing() { return playing }, get rate() { return rate },
    play() { if (t >= scene.duration) t = 0; playing = true; last = null },
    pause() { playing = false; last = null },
    seek(v) { t = Math.min(scene.duration, Math.max(0, v)); last = null },
    speed(v) { rate = Math.min(4, Math.max(0.25, v)) },
    /** `now` en ms. → true si el instante ha cambiado. Un salto de más de 1 s (pestaña dormida) no se recupera. */
    tick(now) {
      if (!playing) return false
      const dt = last === null ? 0 : Math.min(1000, Math.max(0, now - last)) / 1000
      last = now
      if (!dt) return false
      t += dt * rate
      if (t >= scene.duration) { if (scene.loop) t %= scene.duration; else { t = scene.duration; playing = false } }
      return true
    },
    next() { const m = scene.markers.find(k => k.t > t + 0.01); if (m) this.seek(m.t); return !!m },
  }
}

/** Texto del marcador vigente en `t`. */
export const markerAt = (scene, t) => scene.markers.filter(m => m.t <= t + 1e-6).at(-1)?.text || ''
