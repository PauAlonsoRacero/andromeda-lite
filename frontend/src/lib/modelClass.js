/**
 * modelClass.js — clase de un modelo en Andromeda (lote BANCO-RAPIDO-CLASES): «adaptado» (verificado y con perfil), «compatible»
 * (puede usar herramientas, sin verificar o bajo umbral) y «solo_chat» (medido: sin herramientas). La regla vive en el backend
 * (backend/app/core/model_class.py); aquí solo el orden, las claves de texto y la agrupación para la UI.
 */
export const CLASS_ORDER = ['adaptado', 'compatible', 'solo_chat']
export const CLASS_KEY = { adaptado: 'mc.adaptado', compatible: 'mc.compatible', solo_chat: 'mc.solo_chat' }
export const CLASS_SHORT = { adaptado: 'mc.s_adaptado', compatible: 'mc.s_compatible', solo_chat: 'mc.s_solo_chat' }

export function classOf(map, name) {
  const c = map && map[name]
  const k = typeof c === 'string' ? c : c?.class
  return CLASS_ORDER.includes(k) ? k : 'compatible'
}

/** [{cls, names}] en orden adaptado → compatible → solo chat, sin grupos vacíos; dentro, el orden original. */
export function agrupar(names, map) {
  const g = {}
  for (const n of names || []) (g[classOf(map, n)] ||= []).push(n)
  return CLASS_ORDER.filter(c => g[c]?.length).map(c => ({ cls: c, names: g[c] }))
}
