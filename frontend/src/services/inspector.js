// P70: filas del inspector de autoridad efectiva. Solo presenta lo que devuelve el backend: nunca deduce permisos aquí.
export const STATES = ['permitido', 'pendiente', 'bloqueado', 'desconocido']
const ICON = { permitido: '✓', pendiente: '⏸', bloqueado: '⛔', desconocido: '?' }
const CLS = ['read', 'write_new', 'modify', 'delete', 'exec', 'network']

export function rows(dto) {
  const caps = (dto && dto.capabilities) || {}
  return CLS.map((c) => {
    const v = caps[c] || {}
    const state = STATES.includes(v.estado) ? v.estado : 'desconocido'      // lo que falte o no se reconozca: desconocido
    return { cls: c, state, icon: ICON[state], reason: v.motivo || '' }
  })
}

export function sandboxRow(dto) {
  const s = (dto && dto.sandbox) || {}
  const state = STATES.includes(s.estado) ? s.estado : 'desconocido'
  return { state, icon: ICON[state], kind: s.kind || '—', reason: s.motivo || '' }
}
