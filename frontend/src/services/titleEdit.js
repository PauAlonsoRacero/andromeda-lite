// titleEdit.js — edición del título del chat en la barra superior (puro, probado con node --test).
export const MAX_TITLE = 120

/** Título a guardar: recortado, sin saltos de línea y limitado; null si no hay cambio real (vacío o igual al actual). */
export function commitTitle(draft, current) {
  const t = String(draft ?? '').replace(/\s+/g, ' ').trim().slice(0, MAX_TITLE)
  if (!t || t === String(current ?? '')) return null
  return t
}
