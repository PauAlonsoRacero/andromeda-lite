/**
 * palette.js — lógica pura de la paleta de comandos (Ctrl/Cmd+K): puntuación y filtrado.
 * Sin DOM ni red, para poder probarla con `node --test`.
 */
import { formatBinding } from './keymap.js'

const norm = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

/** Puntuación de una acción para una consulta. 0 = no coincide. Todas las palabras de la consulta deben aparecer. */
export function score(action, query) {
  const q = norm(query).trim()
  if (!q) return 1
  const label = norm(action.label)
  const hay = `${label} ${norm((action.keywords || []).join(' '))} ${norm(action.group)}`
  let total = 0
  for (const w of q.split(/\s+/)) {
    if (label.startsWith(w)) total += 30
    else if (label.split(/[\s/·-]+/).some(p => p.startsWith(w))) total += 20
    else if (label.includes(w)) total += 10
    else if (hay.includes(w)) total += 4
    else return 0
  }
  return total
}

/** Filtra y ordena (estable: a igual puntuación, el orden original). */
export function filterActions(actions, query, limit = 40) {
  return actions
    .map((a, i) => ({ a, i, s: score(a, query) }))
    .filter(x => x.s > 0 && !x.a.disabled)
    .sort((x, y) => y.s - x.s || x.i - y.i)
    .slice(0, limit)
    .map(x => x.a)
}

/** Agrupa conservando el orden de aparición: [{group, items}]. */
export function groupActions(actions) {
  const out = []
  for (const a of actions) {
    let g = out.find(x => x.group === a.group)
    if (!g) out.push(g = { group: a.group, items: [] })
    g.items.push(a)
  }
  return out
}

/** Índice siguiente/anterior con vuelta al final/inicio. */
export const step = (cur, delta, len) => (len ? (cur + delta + len) % len : 0)

// ── PMN-017: la paleta consume el registro único de comandos ─────────────────────────────────────────────────────
/**
 * Acciones de paleta a partir del registro (`createRegistry`/`registry` de commands.js): mismo título i18n, mismo
 * atajo (`hint`, según SO), misma disponibilidad (`disabled`) y misma vía de ejecución (`execute`) que la tecla o el botón.
 * `t` traduce la clave i18n; `ctx` es el contexto de `when/enabled`.
 */
export function registryActions(registry, { t = (k) => k, ctx = {}, platform = registry.platform } = {}) {
  return registry.list()
    .filter(d => d.palette !== false && d.kind !== 'approval')
    .map(d => {
      const b = registry.bindingsFor(d.id, platform)[0]
      return {
        id: d.id, group: d.group || 'app', label: t(d.titleKey), keywords: d.keywords || [],
        hint: b ? formatBinding(b, platform) : [],
        disabled: !registry.isEnabled(d.id, ctx),
        run: () => registry.execute(d.id, ctx, 'palette'),
      }
    })
}
