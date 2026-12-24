/**
 * alerts.js — Umbrales por widget (MLOps fase 5). Lógica pura, sin DOM.
 * El usuario puede cambiar los umbrales «atención» y «mal» de un widget; se guardan en el navegador.
 * Se avisa solo al ENTRAR en «mal» (no en cada refresco) y con un enfriamiento para no repetir.
 */
export const COOLDOWN_MS = 10 * 60 * 1000

/** Umbrales efectivos: el override del usuario si es válido, si no los del registro. */
export function effectiveThresholds(w, overrides) {
  const base = w?.thresholds
  const o = overrides?.[w?.id]
  if (!base) return base
  if (!o || !Number.isFinite(o.warn) || !Number.isFinite(o.bad)) return base
  return validOrder(o.warn, o.bad, base.dir) ? { ...base, warn: o.warn, bad: o.bad } : base
}

function validOrder(warn, bad, dir) {
  return dir === 'down' ? warn > bad : warn < bad
}

/** Lee dos campos de texto. Devuelve {th:{warn,bad}} o {error:'number'|'order'}. */
export function parseThresholds(warnText, badText, dir = 'up') {
  const warn = Number(String(warnText).replace(',', '.')), bad = Number(String(badText).replace(',', '.'))
  if (String(warnText).trim() === '' || String(badText).trim() === '' || !Number.isFinite(warn) || !Number.isFinite(bad)) return { error: 'number' }
  if (!validOrder(warn, bad, dir)) return { error: 'order' }
  return { th: { warn, bad } }
}

/** ¿Hay que avisar? Solo al pasar a 'bad' desde otro estado, y no antes de que pase el enfriamiento. */
export function shouldNotify(prev, next, lastAt, now = Date.now()) {
  if (next !== 'bad' || prev === 'bad') return false
  return !lastAt || now - lastAt >= COOLDOWN_MS
}

/** Aplica el diseño guardado: quita de la lista los widgets que el usuario ocultó en esa vista. */
export function visibleWidgets(list, hiddenByTemplate, template) {
  const hidden = new Set(Array.isArray(hiddenByTemplate?.[template]) ? hiddenByTemplate[template] : [])
  return (list || []).filter(w => !hidden.has(w.id))
}

/** Oculta o muestra un widget en una vista; devuelve el objeto nuevo (sin mutar) y no deja listas vacías. */
export function toggleHidden(hiddenByTemplate, template, id) {
  const cur = new Set(Array.isArray(hiddenByTemplate?.[template]) ? hiddenByTemplate[template] : [])
  if (cur.has(id)) cur.delete(id); else cur.add(id)
  const next = { ...(hiddenByTemplate || {}) }
  if (cur.size) next[template] = [...cur]; else delete next[template]
  return next
}
