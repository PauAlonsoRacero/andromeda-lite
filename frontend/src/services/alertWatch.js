/**
 * alertWatch.js — Avisos de Ajustes › General: respuesta fallida, poca memoria y Ollama desconectado.
 * Lógica pura arriba (sin DOM); `startAlertWatch` la conecta con la app.
 *
 *  · Un problema se avisa UNA vez, cuando se confirma en dos lecturas seguidas; no se repite mientras dura ni antes de 10 min.
 *  · Una respuesta fallida solo se avisa si no la tienes delante (en el chat ya se ve el error). Nunca lleva contenido.
 */
import { COOLDOWN_MS } from '../widgets/alerts.js'

export { COOLDOWN_MS }
export const FAILURE_COOLDOWN_MS = 60_000
export const POLL_MS = 30_000
const CONFIRM = 2
const MEMORY_CODES = ['vram_high', 'memory_pressure_critical']       // los emite hardware/sysmon.py: NVIDIA y Apple Silicon
const PREF = { ollama: 'onOllamaDown', memory: 'onVramLow' }

export const newWatch = () => ({ ollamaSeen: false, failedAt: 0, ollama: { bad: 0, told: false, at: 0 }, memory: { bad: 0, told: false, at: 0 } })

/** Lectura de /api/system/sample → {ollama, memory}: true = mal, false = bien, null = sin dato. */
export function readSample(d) {
  const reachable = d?.ollama?.reachable, alerts = d?.sample?.alerts
  return { ollama: typeof reachable === 'boolean' ? !reachable : null,
           memory: Array.isArray(alerts) ? alerts.some(a => MEMORY_CODES.includes(a.code)) : null }
}

/** Qué avisar tras una lectura: [] o los tipos nuevos ('ollama' | 'memory'). Modifica `w`. */
export function onSample(w, read, prefs, now = Date.now()) {
  const out = []
  for (const kind of Object.keys(PREF)) {
    const s = w[kind], bad = read[kind]
    if (bad === null) continue
    if (!bad) { s.bad = 0; s.told = false; if (kind === 'ollama') w.ollamaSeen = true; continue }
    s.bad += 1
    if (s.bad < CONFIRM || s.told || !prefs[PREF[kind]] || (kind === 'ollama' && !w.ollamaSeen)) continue
    s.told = true
    if (s.at && now - s.at < COOLDOWN_MS) continue
    s.at = now
    out.push(kind)
  }
  return out
}

export function onFailure(w, { seen }, prefs, now = Date.now()) {
  if (seen || !prefs.onError || (w.failedAt && now - w.failedAt < FAILURE_COOLDOWN_MS)) return false
  w.failedAt = now
  return true
}

/** 'system' = notificación del sistema; 'app' = aviso dentro de la ventana (espera a que vuelvas si está oculta). */
export function channel({ hidden, prefs, permission }) {
  return hidden && prefs.browserNotif && permission === 'granted' ? 'system' : 'app'
}

/** Arranca la vigilancia y devuelve cómo pararla. Con los dos avisos del sistema apagados no se pide nada. */
export function startAlertWatch({ prefs, chatVisible, fetchSample, toast, text }) {
  const w = newWatch()
  const permission = () => (typeof Notification === 'undefined' ? undefined : Notification.permission)
  const tell = (kind) => {
    if (channel({ hidden: document.hidden, prefs: prefs(), permission: permission() }) === 'system') new Notification('Andromeda', { body: text(kind) })
    else toast.error(text(kind))
  }
  const poll = async () => {
    const p = prefs()
    if (!p.onOllamaDown && !p.onVramLow) return
    if (document.hidden && !p.browserNotif) return                   // nadie lo vería: se mira al volver
    try { onSample(w, readSample(await fetchSample()), prefs()).forEach(tell) } catch { /* sin dato: no se avisa de nada */ }
  }
  const failed = (e) => { if (onFailure(w, { seen: e.detail?.active && !document.hidden && chatVisible() }, prefs())) tell('failed') }
  window.addEventListener('andromeda:chat-failed', failed)
  const timer = setInterval(poll, POLL_MS)
  poll()
  return () => { clearInterval(timer); window.removeEventListener('andromeda:chat-failed', failed) }
}
