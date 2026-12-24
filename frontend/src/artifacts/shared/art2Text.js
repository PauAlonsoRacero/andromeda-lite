// art2Text.js — textos `art2.*` (colaboración persona↔agente en los entornos) en su propio espacio de nombres, cargado bajo demanda.
// Misma política que stores/i18n.js: idioma activo → inglés → la propia clave. `ta` es reactiva (lee un signal).
import { createSignal, createEffect } from 'solid-js'
import { lang } from '../../stores/i18n.js'

const cache = {}
const [version, setVersion] = createSignal(0)
const loaders = {
  es: () => import('../../i18n/art2/es.js'), en: () => import('../../i18n/art2/en.js'), ca: () => import('../../i18n/art2/ca.js'),
  de: () => import('../../i18n/art2/de.js'), fr: () => import('../../i18n/art2/fr.js'), zh: () => import('../../i18n/art2/zh.js'),
}
export async function loadArt2(l) {
  for (const id of new Set([l, 'en'])) {
    if (cache[id] || !loaders[id]) continue
    try { cache[id] = (await loaders[id]()).default } catch { /* sin trozo: se usa el siguiente */ }
  }
  setVersion((v) => v + 1)
}
createEffect(() => { loadArt2(lang()) })
export const fmt = (s, vars = {}) => String(s).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m))
/** Texto `art2.*` (reactivo), con {variables}. */
export function ta(key, vars) {
  version()
  return fmt(cache[lang()]?.[key] ?? cache.en?.[key] ?? key, vars)
}
