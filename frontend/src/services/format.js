// format.js — formatos puros (probados con node --test).
export function fmtBytes(n) {
  if (!Number.isFinite(n) || n < 0) return ''
  if (n < 1024) return `${n} B`
  const u = ['KB', 'MB', 'GB']
  let v = n / 1024, i = 0
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(v >= 10 ? 0 : 1)} ${u[i]}`
}
/** Resumen de qué hará una restauración (fusión): nunca borra. */
export function restoreSummary(rep) {
  if (!rep || !rep.ok) return []
  return [
    { k: 'conversations', n: rep.conversations?.nuevas ?? 0, of: rep.conversations?.total ?? 0 },
    { k: 'memories', n: rep.memories?.nuevas ?? 0, of: rep.memories?.total ?? 0 },
    { k: 'files', n: rep.files?.nuevos ?? 0, of: rep.files?.total ?? 0 },
  ]
}
