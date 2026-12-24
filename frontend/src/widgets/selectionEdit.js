/** selectionEdit.js — Editar solo un fragmento de una respuesta. Lógica pura (sin DOM). */
export const SEL_MIN = 3
export const SEL_MAX = 4000

/** ¿Vale la pena ofrecer la edición para esta selección? */
export function usableSelection(text) {
  const s = typeof text === 'string' ? text.trim() : ''
  return s.length >= SEL_MIN && s.length <= SEL_MAX
}

/** Mensaje que se envía al modelo: el fragmento exacto, la orden y la restricción de tocar solo eso. `tpl` lleva {frag} y {inst}. */
export function buildSelectionPrompt(tpl, fragment, instruction) {
  const frag = String(fragment || '').trim().slice(0, SEL_MAX)
  const inst = String(instruction || '').trim().slice(0, 1000)
  if (!frag || !inst) return null
  // split/join: el fragmento puede contener «$&» u otros patrones que replace() interpretaría.
  return tpl.split('{frag}').join(frag).split('{inst}').join(inst)
}
