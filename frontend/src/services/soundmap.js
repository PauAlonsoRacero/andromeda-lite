/**
 * soundmap.js — SND-04: mapa de acciones y sonido (Apéndice B.3), en código. La prueba de tripwire comprueba que cada
 * llamada a playSound del código es un evento de este mapa y que el nivel coincide con el del manifiesto.
 * Umbrales: un sonido de «terminado» solo si la operación tardó más que esto o la ventana no tenía el foco.
 */
export const THRESHOLD_MS = { chat: 8000, agent: 15000, terminal: 30000, approval: 4000 }

export const SOUND_MAP = {
  welcome: 'essentials', ready: 'complete', close: 'complete', panel_open: 'complete', palette: 'complete', pin: 'complete',
  incognito_on: 'complete', incognito_off: 'complete', send: 'complete', task_done: 'essentials', error: 'essentials',
  copy: 'complete', new_item: 'complete', delete: 'complete', record_start: 'essentials', record_stop: 'essentials',
  approval_needed: 'essentials', plan_ready: 'essentials', emergency: 'essentials', warning: 'essentials',
  success: 'essentials', bell: 'complete', update_available: 'essentials',
}
// Acciones del mapa marcadas «Nunca»: no pueden aparecer en el código
export const NEVER = ['minimize', 'maximize', 'switchTab', 'expand', 'collapse', 'panelClose', 'receive', 'queue', 'regenerate',
  'stream', 'approve', 'deny', 'step', 'model_loaded', 'download_progress', 'theme_change', 'memory_autosave', 'toggleOff']

/** ¿Debe sonar «terminado»? Solo por encima del umbral o sin foco (una vez por operación). */
export function shouldSoundDone(kind, elapsedMs, focused) {
  return !focused || (Number(elapsedMs) || 0) > (THRESHOLD_MS[kind] ?? THRESHOLD_MS.chat)
}
