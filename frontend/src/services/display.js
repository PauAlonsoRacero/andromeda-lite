// Pantalla y calidad de render. Funciones puras (se prueban sin navegador) + `readDisplay()` que lee el entorno.
//
// Niveles por resolución FÍSICA (píxeles reales = ancho CSS × devicePixelRatio):
//   1080p ≤ 2200 · 2k ≤ 3000 · 4k > 3000.
// Escala automática de la interfaz: si el sistema no escala (DPR 1) en una pantalla de ancho CSS grande,
// la interfaz saldría diminuta; se amplía en pasos de 0.25 hasta 1.5. Con DPR ≥ 1.5 el sistema ya escala.

export const TIERS = ['1080p', '2k', '4k']

export function tierOf(physicalWidth) {
  const w = Number(physicalWidth) || 0
  if (w > 3000) return '4k'
  if (w > 2200) return '2k'
  return '1080p'
}

export function autoUiScale(cssWidth, dpr) {
  const w = Number(cssWidth) || 0, d = Number(dpr) || 1
  if (d >= 1.5 || w < 2400) return 1
  const raw = w / 1920
  return Math.min(1.5, Math.max(1, Math.floor(raw * 4) / 4))
}

/** 'auto' | número (0.8–1.6). Cualquier otra cosa → 1. */
export function resolveUiScale(setting, cssWidth, dpr) {
  if (setting === 'auto') return autoUiScale(cssWidth, dpr)
  const n = Number(setting)
  return Number.isFinite(n) && n >= 0.8 && n <= 1.6 ? n : 1
}

export const QUALITIES = ['high', 'balanced', 'low']

/** Calidad automática: pantallas enormes o equipos justos recortan los efectos más caros. */
export function autoQuality({ tier, cores, memoryGb }) {
  const c = Number(cores) || 4, m = Number(memoryGb) || 8
  if (c <= 2 || m <= 2) return 'low'
  if (tier === '4k' && (c <= 4 || m <= 4)) return 'low'
  if (tier === '4k' || c <= 4 || m <= 4) return 'balanced'
  return 'high'
}

export function resolveQuality(setting, env) {
  return QUALITIES.includes(setting) ? setting : autoQuality(env)
}

export function readDisplay(win = globalThis) {
  const dpr = win.devicePixelRatio || 1
  const sw = win.screen?.width || win.innerWidth || 1920
  const nav = win.navigator || {}
  return { dpr, cssWidth: sw, physicalWidth: Math.round(sw * dpr), tier: tierOf(sw * dpr),
           cores: nav.hardwareConcurrency || 4, memoryGb: nav.deviceMemory || 8 }
}

/** Escala del PNG exportado: nítido en pantallas densas, sin pasarse de 3. */
export function exportScale(dpr) {
  return Math.min(3, Math.max(2, Math.ceil(Number(dpr) || 1)))
}

/** Aplica nivel, escala y calidad al documento. Devuelve lo aplicado (útil para los tests). */
export function applyDisplay(doc, env, { uiScale = 'auto', quality = 'auto', textScale = 1 } = {}) {
  const base = resolveUiScale(uiScale, env.cssWidth, env.dpr)
  const scale = Math.round(base * cleanTextScale(textScale) * 1000) / 1000          // PMN-027: la escala de texto se compone con la de la interfaz
  const q = resolveQuality(quality, env)
  const root = doc.documentElement
  root.dataset.res = env.tier
  root.dataset.quality = q
  root.style.setProperty('--ui-scale', String(scale))
  if (scale === 1) root.style.removeProperty('zoom'); else root.style.setProperty('zoom', String(scale))
  return { scale, quality: q, tier: env.tier }
}

// ── PMN-027: preferencias del sistema (tema, movimiento, contraste, transparencia, texto) y cambios de pantalla ───────────────
// Todo es puro y se prueba sin navegador; `readSystemPrefs`/`watchDisplay` reciben `win` por inyección. Nada de esto concede poderes:
// solo cambia cómo se ve la interfaz. El valor 'system' sigue al SO; 'on'/'off' (o 'light'/'dark') es un override de la persona.
export const THEME_MODES = ['system', 'light', 'dark']
export const TRI_MODES = ['system', 'on', 'off']
export const TEXT_SCALES = [0.9, 1, 1.15, 1.3, 1.5, 2]

export const cleanThemeMode = (v) => (THEME_MODES.includes(v) ? v : 'legacy')       // 'legacy' = usar el ajuste de tema ya existente
export const cleanTri = (v) => (TRI_MODES.includes(v) ? v : 'system')
export function cleanTextScale(v) {
  const n = Number(v)
  return Number.isFinite(n) && n >= 0.8 && n <= 2 ? n : 1
}

/** Tema efectivo: 'system' sigue al SO; 'light'/'dark' mandan; cualquier otra cosa → el tema anterior (compatibilidad). */
export function resolveTheme(mode, systemDark, legacy = 'dark') {
  if (mode === 'light' || mode === 'dark') return mode
  if (mode === 'system') return systemDark ? 'dark' : 'light'
  return legacy === 'light' ? 'light' : 'dark'
}

/** Lo que el SO pide ahora (feature detection: sin matchMedia → todo falso, nunca se inventa una preferencia). */
export function readSystemPrefs(win = globalThis) {
  const mm = (q) => { try { return !!win.matchMedia?.(q)?.matches } catch { return false } }
  return { dark: mm('(prefers-color-scheme: dark)'), reduceMotion: mm('(prefers-reduced-motion: reduce)'),
           contrastMore: mm('(prefers-contrast: more)'), forcedColors: mm('(forced-colors: active)'),
           reduceTransparency: mm('(prefers-reduced-transparency: reduce)') }
}

const tri = (setting, sys) => (setting === 'on' ? true : setting === 'off' ? false : !!sys)

/** settings: {theme, legacyTheme, reduceMotion, contrast, transparency (system|on|off), textScale}; system: readSystemPrefs(); ctx: {onBattery}.
 *  `lowEffects`: se recortan efectos caros cuando el SO o la batería lo piden (la legibilidad manda sobre la estética glass). */
export function resolvePrefs(settings = {}, system = {}, ctx = {}) {
  const reduceMotion = tri(settings.reduceMotion, system.reduceMotion)
  const contrastMore = tri(settings.contrast, system.contrastMore)
  const forcedColors = !!system.forcedColors                                       // no es una opción: lo impone el SO
  const reduceTransparency = tri(settings.transparency, system.reduceTransparency) || contrastMore || forcedColors
  const reasons = []
  if (reduceMotion) reasons.push('motion'); if (contrastMore) reasons.push('contrast'); if (forcedColors) reasons.push('forced-colors')
  if (ctx.onBattery) reasons.push('battery')
  return { theme: resolveTheme(cleanThemeMode(settings.theme), !!system.dark, settings.legacyTheme), reduceMotion, contrastMore, forcedColors,
           reduceTransparency, textScale: cleanTextScale(settings.textScale), lowEffects: reasons.length > 0, reasons }
}

/** Atributos en <html> (los consumen pmn-a11y.css y el registro de cliente). Devuelve lo escrito. */
export function applyPrefs(doc, r) {
  const el = doc.documentElement
  const set = (k, on, v = '1') => { if (on) el.dataset[k] = v; else delete el.dataset[k] }
  set('reduceMotion', r.reduceMotion); set('forcedColors', r.forcedColors); set('lowEffects', r.lowEffects)
  set('contrast', r.contrastMore, 'more'); set('reduceTransparency', r.reduceTransparency)
  return { ...r }
}

/** Clave estable de «en qué pantalla está la ventana»: cambia al moverla entre monitores o al cambiar escala/resolución. */
export function screenKey(win = globalThis) {
  const s = win.screen || {}
  return [win.devicePixelRatio || 1, s.width || 0, s.height || 0, s.left ?? s.availLeft ?? 0, s.top ?? s.availTop ?? 0].join('|')
}

/**
 * Observa DPR y pantalla y avisa con `onChange({key, dpr})`. La consulta `(resolution: Ndppx)` solo avisa del cambio desde ESE valor, así que
 * se REARMA tras cada aviso (antes se quedaba escuchando el DPR inicial: a partir del segundo cambio de monitor no avisaba). Devuelve dispose.
 */
export function watchDisplay(win = globalThis, onChange = () => {}) {
  let mq = null, dead = false, last = screenKey(win)
  const fire = () => { if (dead) return; const key = screenKey(win); if (key === last) return; last = key; onChange({ key, dpr: win.devicePixelRatio || 1 }) }
  const onDpr = () => { arm(); fire() }
  function arm() {
    mq?.removeEventListener?.('change', onDpr)
    let q = null
    try { q = win.matchMedia?.(`(resolution: ${win.devicePixelRatio || 1}dppx)`) || null } catch { q = null }
    mq = q
    mq?.addEventListener?.('change', onDpr)
  }
  arm()
  win.addEventListener?.('resize', fire)
  win.addEventListener?.('focus', fire)                                          // un monitor nuevo suele notarse al volver el foco
  return () => { dead = true; mq?.removeEventListener?.('change', onDpr); win.removeEventListener?.('resize', fire); win.removeEventListener?.('focus', fire) }
}

/**
 * Restaura los límites guardados de una ventana en un área VISIBLE. Puro.
 * saved: {x,y,width,height}|null · areas: [{x,y,width,height,primary?}] (áreas de trabajo de los monitores conectados ahora).
 * Elige el monitor con más solape (o el principal si ninguno la ve), recorta el tamaño al área y mete la ventana entera dentro.
 * Sin áreas conocidas → null (que decida el llamante: nunca se inventa una posición).
 */
export function restoreBounds(saved, areas, { minWidth = 640, minHeight = 480, fallback = { width: 1280, height: 800 } } = {}) {
  const ok = (a) => a && [a.x, a.y, a.width, a.height].every(Number.isFinite) && a.width > 0 && a.height > 0
  const list = (areas || []).filter(ok)
  if (!list.length) return null
  const primary = list.find((a) => a.primary) || list[0]
  const valid = ok(saved)
  const w0 = valid ? saved.width : fallback.width, h0 = valid ? saved.height : fallback.height
  const overlap = (a) => valid ? Math.max(0, Math.min(saved.x + saved.width, a.x + a.width) - Math.max(saved.x, a.x)) *
                                 Math.max(0, Math.min(saved.y + saved.height, a.y + a.height) - Math.max(saved.y, a.y)) : 0
  let area = primary, best = 0
  for (const a of list) { const o = overlap(a); if (o > best) { best = o; area = a } }
  const width = Math.min(Math.max(w0, Math.min(minWidth, area.width)), area.width)
  const height = Math.min(Math.max(h0, Math.min(minHeight, area.height)), area.height)
  const cl = (v, lo, hi) => Math.min(Math.max(v, lo), hi)
  const cx = valid && best > 0 ? saved.x : area.x + (area.width - width) / 2
  const cy = valid && best > 0 ? saved.y : area.y + (area.height - height) / 2
  const x = Math.round(cl(cx, area.x, area.x + area.width - width)), y = Math.round(cl(cy, area.y, area.y + area.height - height))
  const out = { x, y, width: Math.round(width), height: Math.round(height) }
  return { ...out, changed: !valid || out.x !== saved.x || out.y !== saved.y || out.width !== saved.width || out.height !== saved.height, moved_to_primary: area === primary && best === 0 }
}

const SYS_QUERIES = ['(prefers-color-scheme: dark)', '(prefers-reduced-motion: reduce)', '(prefers-contrast: more)', '(forced-colors: active)',
                     '(prefers-reduced-transparency: reduce)']
/** Avisa con `readSystemPrefs()` cuando el SO cambia tema/contraste/movimiento en caliente. Sin matchMedia no hace nada. Devuelve dispose. */
export function watchSystemPrefs(win = globalThis, onChange = () => {}) {
  const subs = []
  const fire = () => onChange(readSystemPrefs(win))
  for (const q of SYS_QUERIES) {
    try { const m = win.matchMedia?.(q); if (m?.addEventListener) { m.addEventListener('change', fire); subs.push(m) } } catch { /* sin soporte */ }
  }
  return () => subs.forEach((m) => m.removeEventListener?.('change', fire))
}
