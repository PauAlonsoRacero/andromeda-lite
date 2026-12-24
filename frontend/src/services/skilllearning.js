/** skilllearning.js — NEW-01/20/26/63: lógica pura del panel «Aprender skills». Nada aquí aprueba ni activa:
 * lo decide el servidor, y solo tras la aprobación explícita de la persona. */
export const TRIAL_STATES = ['trial', 'ready', 'promoted', 'retired', 'expired', 'reverted']

/** Líneas de un diff unificado con su tipo, para pintarlo (añadida, quitada, cabecera o contexto). */
export function diffLines(diff) {
  return String(diff || '').split('\n').filter((l) => l !== '').map((l) => ({
    text: l,
    kind: l.startsWith('+++') || l.startsWith('---') || l.startsWith('@@') ? 'hdr' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : 'ctx',
  }))
}

/** Clave i18n del estado de una skill a prueba (desconocido → «a prueba», nunca vacío). */
export const trialKey = (s) => 'learn.st_' + (TRIAL_STATES.includes(s) ? s : 'trial')

/** Texto de una entrada del registro de la sesión: [clave i18n, detalle sin traducir]. */
export function logLine(e) {
  if (!e) return ['', '']
  switch (e.kind) {
    case 'reading': return ['learn.log_reading', `${e.title || e.conv} (${e.usable}/${e.runs})`]
    case 'skipped': return ['learn.log_skipped', e.conv]
    case 'pattern': return ['learn.log_pattern', (e.pattern || []).join(' → ') + ` ×${e.support}`]
    case 'proposal': return ['learn.log_proposal', e.name]
    case 'no_pattern': return ['learn.log_none', '']
    case 'steer': return ['learn.log_steer', [...(e.excluded || []), e.focus || ''].filter(Boolean).join(', ')]
    case 'stop': return ['learn.log_stop', '']
    case 'done': return ['learn.log_done', '']
    default: return ['learn.log_start', String(e.total ?? '')]
  }
}

/** ¿Hay que pedir otro paso? Solo mientras la sesión sigue en marcha y la persona no la ha parado. */
export const shouldStep = (s, stopped) => !!s && s.state === 'running' && !stopped

/** Cuerpo de aprobación: siempre `approved: true` explícito; las ampliaciones de capacidad solo con la casilla marcada. */
export const approveBody = (ack) => (ack ? { approved: true, capability_ack: true } : { approved: true })
