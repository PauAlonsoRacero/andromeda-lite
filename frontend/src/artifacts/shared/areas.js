/**
 * areas.js — ART2-026: modelo común de áreas del entorno (barra superior, conversación, lienzo) con F6, foco restaurado, diálogo de
 * atajos y anuncios por hitos. Puro (se prueba con `node --test`); «Primary» = ⌘ en macOS y Ctrl en el resto vía commands.js/keymap.js.
 */
import { formatBinding } from '../../services/keymap.js'

export const ENV_AREAS = ['topbar', 'chat', 'canvas', 'dock']
/** Comandos del entorno en el registro ÚNICO (no hay teclas a mano). Escape NO va aquí: lo atiende cada nivel (menú → expandido → diálogo). */
export const ENV_COMMANDS = [
  { id: 'env.area.next', titleKey: 'art2.sc_area_next', group: 'env', scope: 'app', bindings: ['F6'], palette: false },
  { id: 'env.area.prev', titleKey: 'art2.sc_area_prev', group: 'env', scope: 'app', bindings: ['Shift+F6'], palette: false },
  { id: 'env.shortcuts', titleKey: 'art2.sc_shortcuts', group: 'env', scope: 'app', bindings: ['Primary+/'], palette: false },
]
/** Registra (una vez) los comandos del entorno en el registro; idempotente. */
export function registerEnvCommands(reg) {
  for (const c of ENV_COMMANDS) if (!reg.get(c.id)) reg.register(c)
  return reg
}

/** Siguiente área habilitada en el ciclo (dir = 1 | -1). `current` desconocida → la primera/última. */
export function nextArea(current, dir = 1, enabled = ENV_AREAS, order = ENV_AREAS) {
  const list = order.filter((a) => enabled.includes(a))
  if (!list.length) return null
  const i = list.indexOf(current)
  if (i < 0) return dir > 0 ? list[0] : list[list.length - 1]
  return list[(i + dir + list.length) % list.length]
}

/** Recuerda el último elemento enfocado de cada área y lo restaura (si sigue en el documento). */
export function createAreaFocus({ getEl, order = ENV_AREAS } = {}) {
  const last = new Map()
  const ok = (el) => el && el.isConnected !== false && typeof el.focus === 'function'
  return {
    remember(area, el) { if (ok(el)) last.set(area, el) },
    enter(area) {
      const el = ok(last.get(area)) ? last.get(area) : getEl?.(area)
      if (!ok(el)) return false
      el.focus()
      return true
    },
    cycle(current, dir, enabled = order) { const n = nextArea(current, dir, enabled, order); return n && this.enter(n) ? n : null },
  }
}

/** Devuelve el foco a quien lo tenía antes de abrir un diálogo/menú (si sigue ahí; si no, al respaldo). */
export function createFocusReturn() {
  let origin = null
  return {
    save(el) { origin = el || null },
    restore(fallback) {
      const t = origin && origin.isConnected !== false && typeof origin.focus === 'function' ? origin : fallback
      origin = null
      if (t && typeof t.focus === 'function') { t.focus(); return true }
      return false
    },
  }
}

/** Filas del diálogo de atajos: comandos del registro (por plataforma) + los propios del editor. */
export function shortcutRows(reg, platform = reg.platform) {
  const rows = ENV_COMMANDS.map((c) => ({ id: c.id, titleKey: c.titleKey, keys: (reg.bindingsFor?.(c.id, platform) || c.bindings).map((b) => formatBinding(b, platform)) }))
  const own = [['art2.step_undo', ['Primary+Z']], ['art2.step_redo', ['Primary+Shift+Z']], ['art2.sc_escape', ['Escape']], ['art2.sc_save', ['Primary+S']], ['art2.sc_bold', ['Primary+B']], ['art2.sc_italic', ['Primary+I']]]
  return [...rows, ...own.map(([titleKey, b]) => ({ id: titleKey, titleKey, keys: b.map((x) => formatBinding(x, platform)) }))]
}

/** Tecla de Deshacer/Rehacer del entorno: 'undo' | 'redo' | null. Dentro de un campo de texto manda el propio campo. */
export function stepKey(e) {
  if (!(e.metaKey || e.ctrlKey) || e.altKey || e.isComposing) return null
  const el = e.target
  if (el?.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el?.tagName || '')) return null
  const k = String(e.key).toLowerCase()
  return k === 'z' ? (e.shiftKey ? 'redo' : 'undo') : k === 'y' && !e.shiftKey ? 'redo' : null
}
/** ¿Hay pasos? Un artefacto anterior a la 1.2 aún no trae la lista: se sabe por la revisión. */
export const canStep = (a, dir) => (Array.isArray(a?.hist?.back) ? (dir === 'undo' ? a.hist.back : a.hist.fwd || []).length > 0 : dir === 'undo' && (a?.revision || 0) > 1)

/** Hitos que se anuncian (nunca por pulsación ni por token). `prev`/`next`: { saved, conflict, revision, actor }. */
export function envMilestones(prev, next) {
  const out = []
  const p = prev || {}, n = next || {}
  if (n.conflict && !p.conflict) out.push({ level: 'assertive', key: 'art2.sr_conflict', vars: {} })
  if (n.revision > (p.revision || 0) && n.actor === 'agent') out.push({ level: 'polite', key: 'art2.sr_revision', vars: { rev: n.revision } })
  if (n.undone && !p.undone) out.push({ level: 'polite', key: 'art2.sr_undo', vars: {} })
  return out
}

/** Escape sale un nivel: devuelve cuál cerrar según lo abierto (de dentro afuera) o null. */
export function escapeLevel({ popover = false, dialog = false, expanded = false } = {}) {
  return dialog ? 'dialog' : popover ? 'popover' : expanded ? 'expanded' : null
}
