/**
 * motion.js — fluidez de las animaciones (60 / 120 fps) y duraciones comunes.
 * Una página web no puede imponer la frecuencia de la pantalla: el navegador pinta a la que admite el monitor. Lo que sí se puede es
 * ajustar el PRESUPUESTO por fotograma: a 60 fps hay 16,6 ms; a 120, 8,3 ms. «120» simplifica los efectos más caros (desenfoques animados,
 * sombras grandes que cambian) para llegar a tiempo; «60» deja el aspecto completo. «Auto» usa lo que mide la pantalla.
 */
export const FPS_CHOICES = ['auto', '60', '120']
/** Duraciones únicas de la interfaz (ms). El cierre es más corto que la apertura, como en macOS. */
function duration(name, fallback) {
  if (typeof getComputedStyle !== 'function' || !globalThis.document?.documentElement) return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue('--motion-' + name).trim()
  return /^(?:[0-9]*[.])?[0-9]+m?s$/.test(value) ? parseFloat(value) * (value.endsWith('ms') ? 1 : 1000) : fallback
}
export const DUR = {
  get drawer() { return duration('drawer', 280) },
  get exit() { return duration('exit', 224) },
  get fast() { return duration('fast', 140) },
  get base() { return duration('base', 220) },
  get slow() { return duration('slow', 360) },
  get out() { return duration('out', 200) },
}
/** Margen para desmontar tras una animación de cierre: la animación debe terminar ANTES de quitar el nodo. */
export const UNMOUNT_AFTER = DUR.out + 40

export const cleanFps = (v) => (FPS_CHOICES.includes(String(v)) ? String(v) : 'auto')

/** Redondea una frecuencia medida a una de las habituales (30, 48, 60, 75, 90, 120, 144, 165, 240). */
export function snapHz(hz) {
  const known = [30, 48, 60, 75, 90, 120, 144, 165, 240]
  const n = Number(hz)
  if (!Number.isFinite(n) || n <= 0) return 60
  return known.reduce((best, k) => (Math.abs(k - n) < Math.abs(best - n) ? k : best), known[0])
}

/** Frecuencia a partir de los intervalos entre fotogramas (ms): mediana, robusta a los tirones. */
export function hzFromIntervals(intervals) {
  const xs = (intervals || []).filter((x) => x > 2 && x < 100).sort((a, b) => a - b)
  if (xs.length < 5) return 60
  const med = xs[Math.floor(xs.length / 2)]
  return snapHz(1000 / med)
}

/** Lo que se aplica: `target` (60 o 120) y si la pantalla lo limita. */
export function resolveFps(setting, measuredHz) {
  const hz = snapHz(measuredHz)
  const wanted = setting === '60' ? 60 : setting === '120' ? 120 : (hz >= 100 ? 120 : 60)
  return { target: wanted, measured: hz, capped: wanted > hz + 5 }
}

/** Cadencia real de callbacks. Conservamos pausas largas que la mediana de Hz descarta. */
export function frameStats(samples) {
  const values = samples.filter(x => Number.isFinite(x) && x > 0).sort((a, b) => a - b)
  const n = values.length
  if (!n) return null
  const ms = values.reduce((a, b) => a + b, 0)
  return { frames: n, fps: Math.round(10000 * n / ms) / 10,
    p95_ms: Math.round(values[Math.ceil(n * .95) - 1] * 10) / 10,
    max_ms: Math.round(values[n - 1] * 10) / 10, stalls_50ms: values.filter(x => x >= 50).length }
}

/** Mide la frecuencia de la pantalla durante `ms` con requestAnimationFrame. */
export function measureRefresh(ms = 700, raf = globalThis.requestAnimationFrame, now = () => globalThis.performance.now(), report) {
  return new Promise((res) => {
    if (!raf) { res(60); return }
    const ts = []; const t0 = now()
    const tick = (t) => {
      ts.push(t ?? now())
      if (now() - t0 >= ms) {
        const intervals = ts.slice(1).map((x, i) => x - ts[i])
        res(hzFromIntervals(intervals))
        report?.(frameStats(intervals))
        return
      }
      raf(tick)
    }
    raf(tick)
  })
}

export function applyFps(doc, { target, measured, capped }) {
  const r = doc.documentElement
  r.dataset.fps = String(target)
  r.dataset.hz = String(measured)
  r.style.setProperty('--fps-target', String(target))
  if (capped) r.dataset.fpsCapped = '1'; else delete r.dataset.fpsCapped
}

/**
 * Desplazamiento inicial (px) del contenido del chat cuando el panel de progreso se acopla o se suelta.
 * El padding de <main> cambia de golpe (un solo reflujo) y el contenido «viaja» con transform (compositor, sin reflujos
 * por fotograma) desde donde estaba hasta su sitio. El contenido está centrado: se mueve la mitad del ancho del panel.
 * Acoplar → venía de la derecha (+); soltar → venía de la izquierda (−); sin cambio → 0.
 */
export function dockShift(wasDocked, isDocked, panelW = 360) {
  if (!!wasDocked === !!isDocked) return 0
  return (isDocked ? 1 : -1) * Math.round(panelW / 2)
}

/**
 * PMN-027: seguimiento de la frecuencia MEDIDA por pantalla. Se conserva el máximo mientras sea la MISMA pantalla (WebKit limita rAF a 30 Hz
 * en ventanas ocultas: una medida baja allí no es la frecuencia real), pero al cambiar de pantalla (clave de `screenKey`) se empieza de cero,
 * así un monitor de 60 Hz no hereda los 120 Hz del anterior.
 */
export function createRefreshTracker() {
  let key = null, max = 0
  return {
    observe(hz, screen) {
      const v = Number(hz)
      if (screen !== key) { key = screen; max = 0 }
      if (Number.isFinite(v) && v > 0) max = Math.max(max, v)
      return max || 60
    },
    reset() { key = null; max = 0 },
    get value() { return max || 60 },
  }
}
