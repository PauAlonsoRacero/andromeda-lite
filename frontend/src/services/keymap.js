/**
 * keymap.js — PMN-018: teclas por plataforma, sin dependencias ni DOM (se prueba con `node --test`).
 *
 * Reglas de §5/§6 del maestro:
 *  - «Primary» = Meta (⌘) en macOS y Ctrl en Windows/Linux. NUNCA «ctrl || meta».
 *  - Se ignoran eventos de composición (IME), keyCode 229, teclas muertas y AltGr (Ctrl+Alt en Windows).
 *  - Nunca se capturan atajos del SO (Cmd+`, Cmd+Space, Alt+F4, Alt+Tab…) ni Ctrl+C dentro de un terminal.
 *  - Una tecla «a pelo» (imprimible) no dispara comandos con el foco en un control de texto o en el terminal.
 */

export const SCOPES = ['app', 'project', 'editor', 'compositor', 'terminal', 'modal']
export const PROFILE_VERSION = 1
export const PROFILE_KEY = 'andromeda_keymap_profile'

// ── Plataforma ───────────────────────────────────────────────────────────────────────────────────────────────────
/** 'mac' | 'windows' | 'linux'. iOS cuenta como mac (misma convención de teclas). */
export function detectPlatform(nav = globalThis.navigator) {
  const s = `${nav?.userAgentData?.platform || ''} ${nav?.platform || ''} ${nav?.userAgent || ''}`
  if (/Mac|iPhone|iPad|iPod/i.test(s)) return 'mac'
  if (/Win/i.test(s)) return 'windows'
  return 'linux'
}

// ── Parseo / normalización ───────────────────────────────────────────────────────────────────────────────────────
const MOD_ALIAS = {
  primary: 'Primary', mod: 'Primary', cmdorctrl: 'Primary', commandorcontrol: 'Primary',
  ctrl: 'Ctrl', control: 'Ctrl', meta: 'Meta', cmd: 'Meta', command: 'Meta', win: 'Meta', super: 'Meta',
  alt: 'Alt', option: 'Alt', opt: 'Alt', shift: 'Shift',
}
const MOD_ORDER = ['Primary', 'Ctrl', 'Meta', 'Alt', 'Shift']
const KEY_ALIAS = { esc: 'escape', return: 'enter', space: ' ', spacebar: ' ', period: '.', comma: ',', backquote: '`', backtick: '`', plus: '+', del: 'delete', left: 'arrowleft', right: 'arrowright', up: 'arrowup', down: 'arrowdown' }
const KEY_LABEL = { ' ': 'Space', escape: 'Esc', enter: 'Enter', tab: 'Tab', arrowleft: '←', arrowright: '→', arrowup: '↑', arrowdown: '↓', backspace: 'Backspace', delete: 'Delete' }

const normKey = (k) => { const l = String(k ?? '').toLowerCase(); return KEY_ALIAS[l] ?? l }

/** 'Primary+Shift+.' → { mods:['Primary','Shift'], key:'.' } o null si no es válido. */
export function parseBinding(str) {
  if (typeof str !== 'string' || !str.trim()) return null
  let s = str.trim(), key
  if (s === '+') key = '+', s = ''
  else if (s.endsWith('++')) key = '+', s = s.slice(0, -2)
  else { const i = s.lastIndexOf('+'); if (i === -1) { key = s; s = '' } else { key = s.slice(i + 1); s = s.slice(0, i) } }
  if (!key) return null
  const mods = new Set()
  for (const raw of s ? s.split('+') : []) {
    const m = MOD_ALIAS[raw.trim().toLowerCase()]
    if (!m || mods.has(m)) return null
    mods.add(m)
  }
  const nk = normKey(key)
  if (MOD_ALIAS[nk] && nk.length > 1) return null          // «Primary+Shift» sin tecla
  return { mods: MOD_ORDER.filter(m => mods.has(m)), key: nk }
}
export function normalizeBinding(str) {
  const p = parseBinding(str)
  return p ? [...p.mods, p.key.length === 1 ? p.key : p.key.replace(/^./, c => c.toUpperCase())].join('+') : null
}
/** Resuelve «Primary» según la plataforma → { ctrl, meta, alt, shift, key }. */
export function resolveBinding(str, platform = detectPlatform()) {
  const p = parseBinding(str)
  if (!p) return null
  const has = (m) => p.mods.includes(m)
  const prim = has('Primary')
  return { ctrl: has('Ctrl') || (prim && platform !== 'mac'), meta: has('Meta') || (prim && platform === 'mac'), alt: has('Alt'), shift: has('Shift'), key: p.key }
}
/** Forma canónica por plataforma (para detectar duplicados reales: «Primary+K» y «Ctrl+K» son lo mismo en Windows). */
export function bindingId(str, platform = detectPlatform()) {
  const r = resolveBinding(str, platform)
  return r ? `${r.ctrl ? 'C' : ''}${r.meta ? 'M' : ''}${r.alt ? 'A' : ''}${r.shift ? 'S' : ''}:${r.key}` : null
}
/** Piezas para mostrar: mac → ['⌘','⇧','.'], Windows → ['Ctrl','Shift','.']. */
export function formatBinding(str, platform = detectPlatform()) {
  const r = resolveBinding(str, platform)
  if (!r) return []
  const mac = platform === 'mac'
  const out = []
  if (r.ctrl) out.push(mac ? '\u2303' : 'Ctrl')
  if (r.alt) out.push(mac ? '⌥' : 'Alt')
  if (r.shift) out.push(mac ? '⇧' : 'Shift')
  if (r.meta) out.push(mac ? '⌘' : 'Win')
  out.push(KEY_LABEL[r.key] || (r.key.length === 1 ? r.key.toUpperCase() : r.key))
  return out
}

// ── Eventos ──────────────────────────────────────────────────────────────────────────────────────────────────────
/** Eventos que nunca deben activar un comando: composición IME, teclas muertas, AltGr. */
export function shouldIgnoreEvent(e, platform = detectPlatform()) {
  if (!e) return true
  if (e.isComposing || e.keyCode === 229) return true
  if (e.key === 'Dead' || e.key === 'Process' || e.key === 'Unidentified' || e.key === 'Compose') return true
  let altgr = false
  try { altgr = !!e.getModifierState?.('AltGraph') } catch { /* sin soporte */ }
  if (altgr) return true
  if (platform === 'windows' && e.ctrlKey && e.altKey) return true      // Windows reporta AltGr como Ctrl+Alt
  return false
}
/** Útil para los que envían con Enter: ¿el Enter pertenece a una composición IME? */
export const isImeComposing = (e) => !!(e && (e.isComposing || e.keyCode === 229))

/** ¿El evento coincide EXACTAMENTE con el binding (modificadores incluidos) en esa plataforma? */
export function matchEvent(e, binding, platform = detectPlatform()) {
  const r = resolveBinding(binding, platform)
  if (!r || !e) return false
  if (!!e.ctrlKey !== r.ctrl || !!e.metaKey !== r.meta || !!e.altKey !== r.alt || !!e.shiftKey !== r.shift) return false
  let ek = normKey(e.key)
  if (r.key === '.') return ek === '.' || ek === '>' || e.code === 'Period'      // layouts donde Mayús+. da «>» (también el Period físico)
  // con Option/Alt (mac) la tecla produce otro carácter: se compara la tecla física letra/dígito
  if (r.alt && typeof e.code === 'string') { const m = /^(?:Key([A-Z])|Digit([0-9]))$/.exec(e.code); if (m) ek = (m[1] || m[2]).toLowerCase() }
  return ek === r.key
}

// ── Reservadas (el SO / el terminal / la edición son dueños) ─────────────────────────────────────────────────────
const RESERVED_ALL = ['Alt+F4', 'Alt+Tab', 'Alt+Shift+Tab', 'Ctrl+Alt+Delete', 'Meta+Tab', 'Meta+Space', 'Meta+`', 'Meta+Shift+`', 'Meta+Q', 'Meta+H', 'Meta+M', 'Ctrl+Space', 'F11']
const RESERVED_EDIT = ['c', 'v', 'x', 'a', 'z', 'y'].flatMap(k => [`Primary+${k}`, `Primary+Shift+${k}`])
const RESERVED_TERMINAL = ['c', 'd', 'z', '\\'].map(k => `Ctrl+${k}`)
/** Motivo por el que un binding no puede usarse, o null. */
export function reservedReason(binding, platform = detectPlatform(), scope = 'app') {
  const id = bindingId(binding, platform)
  if (!id) return 'invalid'
  const hit = (list) => list.some(b => bindingId(b, platform) === id)
  if (hit(RESERVED_ALL)) return 'reserved-os'
  if (scope === 'terminal' && hit(RESERVED_TERMINAL)) return 'reserved-terminal'
  if (hit(RESERVED_EDIT)) return 'reserved-edit'
  return null
}
/** ¿Es una tecla «a pelo» (imprimible, sin Ctrl/Meta)? Esas escriben texto. */
const isBarePrintable = (r) => r.key.length === 1 && !r.ctrl && !r.meta

/** Valida un binding para un ámbito: { ok } o { ok:false, reason }. */
export function validateBinding(binding, platform = detectPlatform(), scope = 'app') {
  const r = resolveBinding(binding, platform)
  if (!r) return { ok: false, reason: 'invalid' }
  const rs = reservedReason(binding, platform, scope)
  if (rs) return { ok: false, reason: rs }
  if (isBarePrintable(r) && !['editor', 'compositor', 'modal'].includes(scope)) return { ok: false, reason: 'bare-printable' }
  return { ok: true }
}

// ── Foco ─────────────────────────────────────────────────────────────────────────────────────────────────────────
/** Dónde está el foco: { scope: terminal|modal|compositor|editor|app, text: boolean }. `data-keyscope` en el DOM manda. */
export function focusInfo(target) {
  if (!target || typeof target.closest !== 'function') return { scope: 'app', text: false }
  const tag = String(target.tagName || '').toUpperCase()
  const text = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!target.isContentEditable
  if (target.closest('.xterm, .term-panel, [data-keyscope="terminal"]')) return { scope: 'terminal', text: true }
  const ds = target.closest('[data-keyscope]')?.getAttribute?.('data-keyscope')
  if (ds === 'compositor' || ds === 'editor') return { scope: ds, text: true }
  if (target.closest('[aria-modal="true"], dialog[open]')) return { scope: 'modal', text }
  return { scope: text ? 'editor' : 'app', text }
}

// ── Perfil (estructura de datos + persistencia local) ────────────────────────────────────────────────────────────
/** Perfil portable: { version, kind, bindings: { [commandId]: string[] | null } }; «Primary» se resuelve por SO. */
export const emptyProfile = () => ({ version: PROFILE_VERSION, kind: 'andromeda-keymap', bindings: {} })
export function isProfileShape(p) {
  return !!p && typeof p === 'object' && p.version === PROFILE_VERSION && p.bindings && typeof p.bindings === 'object' && !Array.isArray(p.bindings)
}
export function saveProfile(profile, { store = globalThis.localStorage, fetchFn } = {}) {
  try {
    const json = JSON.stringify(profile)
    store?.setItem?.(PROFILE_KEY, json)
    // En escritorio (pywebview) localStorage puede no persistir: se refleja en /api/uistate como el resto de ajustes (opt-in por fetchFn).
    fetchFn?.(`/api/uistate/${encodeURIComponent(PROFILE_KEY)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: profile }) })?.catch?.(() => {})
    return !!store?.setItem
  } catch { return false }
}
export function loadProfile({ store = globalThis.localStorage } = {}) {
  try { const p = JSON.parse(store?.getItem?.(PROFILE_KEY) || 'null'); return isProfileShape(p) ? p : null } catch { return null }
}
