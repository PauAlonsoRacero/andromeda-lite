/**
 * commands.js — PMN-017: registro ÚNICO de comandos (command_id canónico, título i18n, handler, when/enabled, ámbito,
 * bindings por SO). Teclado (keymap.js), paleta y menú/botones consumen este registro y ejecutan por `execute()`,
 * así que una acción se dispara una sola vez venga de donde venga.
 *
 * Sin DOM ni Solid: se prueba con `node --test`. Los handlers los enlaza la UI (App.jsx) con `bindHandlers()`.
 * La aprobación de efectos NUNCA tiene tecla: `kind:'approval'` con bindings se rechaza al registrar y al importar un perfil.
 */
import {
  SCOPES, PROFILE_VERSION, detectPlatform, normalizeBinding, bindingId, validateBinding, matchEvent,
  shouldIgnoreEvent, focusInfo, resolveBinding, emptyProfile, isProfileShape, saveProfile, loadProfile,
} from './keymap.js'

const ID_RE = /^[a-z][a-z0-9]*(\.[a-z0-9_-]+)+$/
const PLATFORMS = ['mac', 'windows', 'linux']
const APP_LEVEL = ['app', 'project']

/** ¿Dos comandos pueden competir por la misma tecla? Mismo ámbito, o uno de nivel app que no excluye al otro. */
function overlap(a, b) {
  if (a.scope === b.scope) return true
  const cover = (x, y) => APP_LEVEL.includes(x.scope) && !(x.excludeIn || []).includes(y.scope)
  return cover(a, b) || cover(b, a)
}

export function createRegistry({ platform = detectPlatform(), store } = {}) {
  const defs = new Map()          // id → definición normalizada
  const handlers = new Map()      // id → fn(ctx, source)
  let overrides = {}              // perfil activo: id → string[] | null

  const defaultsFor = (d, pf = platform) => (d.bindingsBy?.[pf] ?? d.bindings ?? []).map(normalizeBinding).filter(Boolean)
  const effective = (d, pf = platform) => {
    if (Object.prototype.hasOwnProperty.call(overrides, d.id)) return (overrides[d.id] || []).map(normalizeBinding).filter(Boolean)
    return defaultsFor(d, pf)
  }
  function conflictsFor(pf, eff = (d) => effective(d, pf)) {
    const byBinding = new Map()
    for (const d of defs.values()) for (const b of eff(d)) {
      const k = bindingId(b, pf); if (!k) continue
      if (!byBinding.has(k)) byBinding.set(k, [])
      byBinding.get(k).push({ d, b })
    }
    const out = []
    for (const [, list] of byBinding) {
      for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) {
        if (overlap(list[i].d, list[j].d)) out.push({ platform: pf, binding: list[i].b, ids: [list[i].d.id, list[j].d.id] })
      }
    }
    return out
  }

  const api = {
    get platform() { return platform },

    register(def) {
      if (!def || !ID_RE.test(def.id || '')) throw new Error(`command_id inválido: ${def?.id}`)
      if (defs.has(def.id)) throw new Error(`command_id duplicado: ${def.id}`)
      const scope = def.scope || 'app'
      if (!SCOPES.includes(scope)) throw new Error(`ámbito desconocido: ${scope}`)
      if (!def.titleKey) throw new Error(`falta titleKey (i18n): ${def.id}`)
      const d = { palette: true, repeatable: false, preventDefault: true, excludeIn: [], ...def, scope }
      const all = [...(d.bindings || []), ...PLATFORMS.flatMap(p => d.bindingsBy?.[p] || [])]
      if (d.kind === 'approval' && all.length) throw new Error(`la aprobación de efectos no puede tener tecla: ${d.id}`)
      for (const pf of PLATFORMS) for (const b of defaultsFor(d, pf)) {
        const v = validateBinding(b, pf, scope)
        if (!v.ok) throw new Error(`binding ${b} no válido para ${d.id} en ${pf}: ${v.reason}`)
      }
      defs.set(d.id, d)
      for (const pf of PLATFORMS) {
        const c = conflictsFor(pf, (x) => defaultsFor(x, pf)).find(x => x.ids.includes(d.id))
        if (c) { defs.delete(d.id); throw new Error(`conflicto de atajo ${c.binding} (${pf}): ${c.ids.join(' / ')}`) }
      }
      return api
    },

    get: (id) => defs.get(id) || null,
    list: () => [...defs.values()],

    /** Enlaza handlers de la UI. Devuelve la función que los desenlaza. */
    bindHandlers(map) {
      const mine = []
      for (const [id, fn] of Object.entries(map || {})) { if (defs.has(id) && typeof fn === 'function') { handlers.set(id, fn); mine.push([id, fn]) } }
      return () => { for (const [id, fn] of mine) if (handlers.get(id) === fn) handlers.delete(id) }
    },

    isEnabled(id, ctx = {}) {
      const d = defs.get(id)
      if (!d || !handlers.has(id)) return false
      try { return (!d.when || !!d.when(ctx)) && (!d.enabled || !!d.enabled(ctx)) } catch { return false }
    },

    /** ÚNICA vía de ejecución (tecla, paleta, menú, botón). */
    execute(id, ctx = {}, source = 'api') {
      const d = defs.get(id)
      if (!d) return { ok: false, reason: 'unknown' }
      if (!api.isEnabled(id, ctx)) return { ok: false, reason: 'disabled' }
      try { handlers.get(id)(ctx, source); return { ok: true } } catch (err) { return { ok: false, reason: 'error', error: err } }
    },

    bindingsFor: (id, pf = platform) => { const d = defs.get(id); return d ? effective(d, pf) : [] },
    defaultsFor: (id, pf = platform) => { const d = defs.get(id); return d ? defaultsFor(d, pf) : [] },

    /**
     * Despacha un keydown. Devuelve null si no es nuestro; si no, { id, consumed:true, ran, reason? }.
     * preventDefault SOLO cuando se consume.
     */
    handleKey(e, ctx = {}) {
      if (!e || e.defaultPrevented) return null                      // otro controlador ya se lo quedó (p. ej. el terminal)
      if (shouldIgnoreEvent(e, platform)) return null
      const info = focusInfo(e.target)
      // Ctrl+C dentro del terminal es del proceso (SIGINT): nunca se interpreta
      if (info.scope === 'terminal' && e.ctrlKey && !e.metaKey && !e.altKey && String(e.key).toLowerCase() === 'c') return null
      const cands = []
      for (const d of defs.values()) {
        for (const b of effective(d)) {
          if (!matchEvent(e, b, platform)) continue
          const r = resolveBinding(b, platform)
          if (info.text && r.key.length === 1 && !r.ctrl && !r.meta) continue   // tecla imprimible a pelo = escribir texto
          if (APP_LEVEL.includes(d.scope) ? (d.excludeIn || []).includes(info.scope) : d.scope !== info.scope) continue
          cands.push({ d, mods: Number(r.ctrl) + Number(r.meta) + Number(r.alt) + Number(r.shift) })
        }
      }
      cands.sort((x, y) => y.mods - x.mods)
      for (const { d } of cands) {
        if (!api.isEnabled(d.id, ctx)) continue                       // deshabilitado: la tecla no se consume
        if (e.repeat && !d.repeatable) { if (d.preventDefault !== false) e.preventDefault?.(); return { id: d.id, consumed: true, ran: false, reason: 'repeat' } }
        const res = api.execute(d.id, ctx, 'key')
        if (!res.ok) continue
        if (d.preventDefault !== false) e.preventDefault?.()
        return { id: d.id, consumed: true, ran: true }
      }
      return null
    },

    // ── Perfil de teclas ──────────────────────────────────────────────────────────────────────────────────────────
    /** Aplica un perfil. Devuelve { applied, rejected:[{id,binding,reason}] }; lo inválido se descarta, lo válido se aplica. */
    setProfile(profile) {
      if (!isProfileShape(profile)) return { applied: 0, rejected: [{ id: null, binding: null, reason: 'invalid-profile' }] }
      const rejected = [], next = {}
      for (const [id, val] of Object.entries(profile.bindings)) {
        const d = defs.get(id)
        if (!d) { rejected.push({ id, binding: null, reason: 'unknown-command' }); continue }
        if (val === null) { next[id] = null; continue }
        if (!Array.isArray(val)) { rejected.push({ id, binding: null, reason: 'invalid' }); continue }
        if (d.kind === 'approval' && val.length) { rejected.push({ id, binding: null, reason: 'approval-no-key' }); continue }
        const ok = []
        for (const raw of val) {
          const n = normalizeBinding(raw)
          const v = n ? PLATFORMS.map(pf => validateBinding(n, pf, d.scope)).find(x => !x.ok) : { ok: false, reason: 'invalid' }
          if (v) rejected.push({ id, binding: raw, reason: v.reason }); else if (!ok.includes(n)) ok.push(n)
        }
        next[id] = ok
      }
      const dropEmpty = () => { for (const [id, val] of Object.entries(profile.bindings)) if (Array.isArray(val) && val.length && Array.isArray(next[id]) && !next[id].length) delete next[id] }   // todo rechazado → se conserva el default
      dropEmpty()
      // conflictos sobre el estado final: gana quien ya tenía la tecla (el cambio del perfil se descarta)
      overrides = next
      for (const pf of PLATFORMS) for (const c of conflictsFor(pf)) {
        for (const id of c.ids) {
          if (next[id] && next[id].some(b => bindingId(b, pf) === bindingId(c.binding, pf))) {
            next[id] = next[id].filter(b => bindingId(b, pf) !== bindingId(c.binding, pf))
            rejected.push({ id, binding: c.binding, reason: `conflict:${c.ids.find(x => x !== id)}` })
            break
          }
        }
      }
      dropEmpty()
      return { applied: Object.keys(next).length, rejected }
    },
    getProfile() { return { version: PROFILE_VERSION, kind: 'andromeda-keymap', bindings: JSON.parse(JSON.stringify(overrides)) } },
    exportProfile() { return JSON.stringify(api.getProfile(), null, 2) },
    importProfile(json) {
      let p; try { p = typeof json === 'string' ? JSON.parse(json) : json } catch { return { applied: 0, rejected: [{ id: null, binding: null, reason: 'invalid-json' }] } }
      return api.setProfile(p)
    },
    /** Restaura los defaults de un comando, o de todos. */
    resetDefaults(id) { if (id) { const { [id]: _drop, ...rest } = overrides; overrides = rest } else overrides = {}; return api },
    saveProfile(opts = {}) { return saveProfile(api.getProfile(), { store, ...opts }) },
    loadProfile(opts = {}) { const p = loadProfile({ store, ...opts }); return p ? api.setProfile(p) : null },

    // ── Diagnóstico ───────────────────────────────────────────────────────────────────────────────────────────────
    conflicts: (pf = platform) => conflictsFor(pf),
    /** Foto estable (ordenada por id) del registro para detectar cambios/duplicados en pruebas. */
    snapshot() {
      return [...defs.values()].sort((a, b) => a.id.localeCompare(b.id)).map(d => ({
        id: d.id, titleKey: d.titleKey, scope: d.scope, kind: d.kind || 'command', palette: d.palette !== false,
        bindings: Object.fromEntries(PLATFORMS.map(pf => [pf, effective(d, pf)])),
      }))
    },
  }
  return api
}

// ── Comandos de la app que ya tenían atajo (PMN-001: App.jsx) ────────────────────────────────────────────────────
// Títulos: claves i18n que ya existen (no se añaden textos nuevos).
export const BUILTIN_COMMANDS = [
  // Paleta: Primary+K (⌘K en macOS, Ctrl+K en Windows/Linux). El terminal conserva Ctrl+K = limpiar.
  { id: 'app.palette.toggle', titleKey: 'pal.sc_palette', group: 'app', scope: 'app', bindings: ['Primary+K'], excludeIn: ['terminal'], palette: false,
    keywords: ['palette', 'paleta', 'commands'] },
  { id: 'app.settings.toggle', titleKey: 'pal.sc_settings', group: 'app', scope: 'app', bindings: ['Primary+,'], keywords: ['settings', 'ajustes', 'preferences'] },
  // Esc cierra ajustes solo si están abiertos; no se consume si no (el resto de Esc sigue a sus dueños).
  { id: 'app.settings.close', titleKey: 'pal.sc_close', group: 'app', scope: 'app', bindings: ['Escape'], palette: false, preventDefault: false,
    when: (c) => !!c.settingsOpen && !c.settingsClosing },
  // Detener todo: acción de seguridad, disponible con cualquier foco (también terminal).
  { id: 'app.emergency.stop', titleKey: 'pal.stop_all', group: 'app', scope: 'app', bindings: ['Primary+Shift+.'], palette: false, safety: true,
    keywords: ['stop', 'detener', 'emergency'] },
]

export function createDefaultRegistry(opts) {
  const r = createRegistry(opts)
  for (const c of BUILTIN_COMMANDS) r.register(c)
  return r
}
/** Registro de la app (plataforma detectada). App.jsx le enlaza los handlers. */
export const registry = createDefaultRegistry()
