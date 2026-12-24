// pmnText.js — textos `pmn.*` en un espacio de nombres propio, cargado bajo demanda (el presupuesto de tamaño de los 6 diccionarios
// principales está agotado). Misma política que stores/i18n.js: idioma activo → inglés → la propia clave. `tp` es reactiva (lee un signal).
import { createSignal, createEffect } from 'solid-js'
import { lang } from '../stores/i18n.js'

const cache = {}
const [version, setVersion] = createSignal(0)
const loaders = {
  es: () => import('../i18n/pmn/es.js'), en: () => import('../i18n/pmn/en.js'), ca: () => import('../i18n/pmn/ca.js'),
  de: () => import('../i18n/pmn/de.js'), fr: () => import('../i18n/pmn/fr.js'), zh: () => import('../i18n/pmn/zh.js'),
}
export async function loadPmn(l) {
  for (const id of new Set([l, 'en'])) {
    if (cache[id] || !loaders[id]) continue
    try { cache[id] = (await loaders[id]()).default } catch { /* sin trozo: se usa el siguiente */ }
  }
  setVersion((v) => v + 1)
}
createEffect(() => { loadPmn(lang()) })
/** Texto `pmn.*` (reactivo). */
export function tp(key) {
  version()
  return cache[lang()]?.[key] ?? cache.en?.[key] ?? key
}
