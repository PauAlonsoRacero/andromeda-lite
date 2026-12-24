/**
 * savestate.js — VIS-06: contrato común del indicador de guardado (guardando, guardado, sin guardar, conflicto).
 * Máquina de estados pura (probada en node) + diferencia por líneas para «Comparar». Un error NUNCA pierde lo escrito:
 * vuelve a «sin guardar» con el texto intacto.
 */
export const SAVE_STATES = ['saved', 'unsaved', 'saving', 'conflict']

const T = {
  saved:    { edit: 'unsaved', save: 'saving' },
  unsaved:  { edit: 'unsaved', save: 'saving', discard: 'saved' },
  saving:   { ok: 'saved', error: 'unsaved', conflict: 'conflict', edit: 'saving' },
  conflict: { overwrite: 'saving', discard: 'saved', edit: 'conflict' },
}

/** Siguiente estado; un evento que no aplica deja el estado como está. */
export function nextSave(state, event) {
  return (T[state] && T[state][event]) || state
}

/** Diferencia por líneas (LCS): [{op:'=', text} | {op:'-', text} (solo en lo guardado) | {op:'+', text} (solo en lo tuyo)]. */
export function lineDiff(server, mine) {
  const a = server || [], b = mine || []
  const n = a.length, m = b.length
  const L = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0))
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
  const out = []
  let i = 0, j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push({ op: '=', text: a[i] }); i++; j++ }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push({ op: '-', text: a[i++] })
    else out.push({ op: '+', text: b[j++] })
  }
  while (i < n) out.push({ op: '-', text: a[i++] })
  while (j < m) out.push({ op: '+', text: b[j++] })
  return out
}
