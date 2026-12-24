/**
 * environments.js — Lógica pura del selector de entornos de Andromeda Code (`/api/code/environments`).
 * Sin DOM ni red: agrupar, ordenar, icono por tipo, texto del motivo y cuándo volver a pedir la pantalla.
 */
export const KINDS = ['local', 'ios', 'android', 'macos', 'windows', 'linux']
export const SCREEN_MS = 1500        // refresco de la pantalla del simulador mientras el panel se ve
export const LIST_MS = 10000         // refresco de la lista (alguien puede arrancar un simulador fuera)

const ICON = { local: 'laptop', ios: 'phone', android: 'androidBot', macos: 'appleLogo', windows: 'windowsLogo', linux: 'linuxBox' }

/** Icono (nombre de Icon.jsx) de un tipo de entorno. */
export const iconOf = (kind) => ICON[kind] || 'monitor'

/** Clave i18n del grupo de un tipo. */
export const groupKey = (kind) => `env.kind.${KINDS.includes(kind) ? kind : 'linux'}`

/** Clave i18n del motivo por el que un entorno no está disponible. */
export const reasonKey = (reason) => `env.reason.${reason || 'unavailable'}`

/** Clave i18n del estado. */
export const stateKey = (state) => (state === 'starting' ? 'env.starting' : `env.state.${state === 'booted' ? 'booted' : state === 'unknown' ? 'unknown' : 'stopped'}`)

/**
 * Agrupa por tipo en el orden de KINDS. Dentro de cada grupo: disponibles y encendidos primero, luego por nombre.
 * Devuelve [{kind, items}] sin grupos vacíos.
 */
export function agrupar(list) {
  const by = new Map(KINDS.map((k) => [k, []]))
  for (const e of list || []) {
    if (!e || !e.id) continue
    const k = KINDS.includes(e.kind) ? e.kind : 'linux'
    by.get(k).push(e)
  }
  const peso = (e) => (e.available ? 0 : 2) + (e.state === 'booted' ? 0 : 1)
  return KINDS.map((kind) => ({
    kind,
    items: by.get(kind).sort((a, b) => peso(a) - peso(b) || String(a.label).localeCompare(String(b.label))),
  })).filter((g) => g.items.length)
}

/** Entorno elegido o, si ya no existe (se borró el simulador), «local». */
export function elegido(list, id) {
  const l = list || []
  return l.find((e) => e.id === id) || l.find((e) => e.id === 'local') || null
}

/** Qué botones mostrar para un entorno. */
export function acciones(e) {
  if (!e || !e.available || e.kind === 'local') return { start: false, stop: false, screen: false }
  const on = e.state === 'booted'
  return { start: !on, stop: on || e.state === 'unknown', screen: !!e.can_screen && on }
}

/** URL de la pantalla con un parámetro que cambia para no reutilizar la imagen anterior. */
export const screenUrl = (id, n = Date.now()) => `/api/code/environments/${encodeURIComponent(id)}/screen?t=${n}`

/** URL de una acción (start | stop | exec). */
export const actionUrl = (id, accion) => `/api/code/environments/${encodeURIComponent(id)}/${accion}`

/** Texto corto bajo el nombre: detalle · estado, o el motivo si no está disponible. */
export function subtitulo(e, t) {
  if (!e) return ''
  if (!e.available) return t(reasonKey(e.reason))
  return [e.detail, e.kind === 'local' ? '' : t(stateKey(e.state))].filter(Boolean).join(' · ')
}

/** Nombre visible: las filas genéricas (este ordenador, o «no hay ninguno de este tipo») se traducen; el resto es el
 *  nombre real del simulador o la VM. */
export const labelOf = (e, t) => (e && KINDS.includes(e.id) ? t(`env.label.${e.id}`) : e?.label || '')

// ── UI-B: estados claros y acciones extra (ejecutar, abrir URL, instalar app, arrancar el motor, instalar lo que falta) ──
/** Fase visible: missing (no instalado) | engine (motor parado) | stopped | starting | booted | unknown. */
export function fase(e) {
  if (!e) return 'missing'
  if (!e.available) return e.reason === 'engine_stopped' ? 'engine' : 'missing'
  return ['booted', 'starting', 'unknown'].includes(e.state) ? e.state : 'stopped'
}

/** Qué más se puede hacer (además de arrancar/apagar/ver pantalla). */
export function extras(e) {
  const f = fase(e)
  const on = f === 'booted'
  return {
    engine: f === 'engine',
    exec: on && !!e.can_exec,
    url: on && !!e.can_open_url,
    app: on && !!e.can_install,
    install: f === 'missing' && !!(e?.install?.pm && e?.install?.pkg),
    hint: f === 'missing' ? (e?.install?.cmd || e?.install?.manual || '') : '',
  }
}

/** Paso para el asistente de instalación (NEW-50): un paquete con su gestor; nada de texto libre. */
export const installStep = (e) => (e?.install?.pm && e?.install?.pkg ? { kind: 'package', target: e.install.pkg, pm: e.install.pm } : null)

/** Mientras algo arranca se pregunta más a menudo. */
export const pollMs = (e) => (fase(e) === 'starting' ? 2000 : LIST_MS)

/** «ls -la /tmp» → ["ls","-la","/tmp"]; respeta comillas simples y dobles. null si queda una comilla abierta. */
export function splitArgs(s) {
  const out = []; let cur = ''; let q = null; let any = false
  for (const ch of String(s || '')) {
    if (q) { if (ch === q) q = null; else cur += ch; continue }
    if (ch === '"' || ch === "'") { q = ch; any = true; continue }
    if (/\s/.test(ch)) { if (cur || any) out.push(cur); cur = ''; any = false; continue }
    cur += ch
  }
  if (q) return null
  if (cur || any) out.push(cur)
  return out
}

/** Texto del error de una acción de entorno: motivo conocido → su clave; si no, la genérica de la acción. */
export const envErrKey = (reason, accion) => (reason === 'bad_url' ? 'pane.br_reason_url_invalid' : ['not_booted', 'bad_app'].includes(reason) ? `env.e_${reason}` : ['start', 'stop'].includes(accion) ? `env.${accion}_failed` : 'err.env_action')
