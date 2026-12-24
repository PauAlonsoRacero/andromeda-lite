/**
 * convKind.js — Tipos de conversación: «chat» (normal) y «code» (agente fijado a una carpeta). Funciones puras, sin DOM.
 *
 * Un chat de Code tiene su propio historial (no aparece en el del chat normal y viceversa) y guarda su configuración de Code
 * (carpeta, perfil, permisos). Se puede convertir uno en otro; `convertPlan` dice qué consecuencias tiene para mostrarlas
 * ANTES de confirmar, y `applyConvert` devuelve la conversación ya convertida sin mutar la original.
 */
export const KINDS = ['chat', 'code']

export const kindOf = (c) => (c && c.kind === 'code' ? 'code' : 'chat')
export const filterByKind = (convs, kind) => (convs || []).filter(c => kindOf(c) === kind && !c.archived && !c.private)   // ni las privadas (incógnito) ni las archivadas no salen en el historial

export function normalizeCode(cfg = {}) {
  return { folderId: String(cfg.folderId || ''), profile: String(cfg.profile || ''), permission: String(cfg.permission || 'ask'), projectMcp: !!cfg.projectMcp,
           ...(cfg.env && cfg.env !== 'local' ? { env: String(cfg.env) } : {}),
           ...(cfg.envProfile ? { envProfile: String(cfg.envProfile) } : {}) }     // perfil de entorno de la sesión (solo si se eligió)
}

/**
 * Consecuencias de convertir `conv` a `to`. `keys` son claves de i18n (`conv.c_*`); `needsFolder` indica que hace falta elegir
 * una carpeta; `ok:false` si no procede (ya es de ese tipo).
 */
export function convertPlan(conv, to) {
  const from = kindOf(conv)
  if (!conv || !KINDS.includes(to) || from === to) return { ok: false, from, to, keys: [], needsFolder: false }
  const keys = []
  let needsFolder = false
  if (to === 'code') {
    needsFolder = !conv.prevCode?.folderId
    keys.push('c_to_code_history', 'c_to_code_agent', 'c_to_code_folder')
    if (conv.projectId) keys.push('c_to_code_project')
  } else {
    keys.push('c_to_chat_history', 'c_to_chat_agent', 'c_to_chat_undo')
  }
  keys.push('c_keeps_messages')
  return { ok: true, from, to, keys, needsFolder }
}

/** Devuelve la conversación convertida (nueva referencia). Al volver a Code se recuerda la carpeta anterior (`prevCode`). */
export function applyConvert(conv, to, code = null) {
  const plan = convertPlan(conv, to)
  if (!plan.ok) return conv
  if (to === 'code') {
    const cfg = normalizeCode(code || conv.prevCode || {})
    if (!cfg.folderId) throw new Error('code_needs_folder')
    const { projectId: _drop, prevCode: _p, ...rest } = conv
    return { ...rest, kind: 'code', code: cfg, ...(conv.projectId ? { prevProjectId: conv.projectId } : {}) }
  }
  const { code: was, kind: _k, prevProjectId: _pp, ...rest } = conv
  return { ...rest, ...(was?.folderId ? { prevCode: was } : {}) }
}
