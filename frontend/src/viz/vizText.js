// vizText.js — textos de los gráficos y animaciones del chat (1.2), cargados con ellos y no al arrancar.
// Idioma activo → inglés → la propia clave. `vt` es reactiva.
import { createSignal, createEffect, createRoot } from 'solid-js'
import { lang } from '../stores/i18n.js'

const loaders = {
  es: () => import('../i18n/viz/es.js'), en: () => import('../i18n/viz/en.js'), ca: () => import('../i18n/viz/ca.js'),
  de: () => import('../i18n/viz/de.js'), fr: () => import('../i18n/viz/fr.js'), zh: () => import('../i18n/viz/zh.js'),
}
const cache = {}
const [version, setVersion] = createSignal(0)
async function load(l) {
  for (const id of new Set([l, 'en'])) {
    if (cache[id] || !loaders[id]) continue
    try { cache[id] = (await loaders[id]()).default } catch { /* sin trozo: se usa el siguiente */ }
  }
  setVersion(v => v + 1)
}
createRoot(() => createEffect(() => { load(lang()) }))

export function vt(key, vars = {}) {
  version()
  const s = cache[lang()]?.[key] ?? cache.en?.[key] ?? key
  return s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m))
}
/** Textos del catálogo de conceptos: solo se traducen las claves «c.…»; lo que escribe el modelo se deja igual. */
export const vtc = (s) => (/^c\.[\w.]+$/.test(s) ? vt(s) : s)
