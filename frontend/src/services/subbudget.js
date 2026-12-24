/**
 * subbudget.js — HAR-A07 en la interfaz: presupuesto AGREGADO de los subagentes de una tarea (llamadas y tokens).
 * Puro: de `run.subBudget` (lo rellena agentRun.js con el último `subagent_done`) a barras con nivel de aviso.
 */
export const WARN = 0.8           // a partir del 80 % la barra avisa

function barra(used, max) {
  if (max == null || !(Number(max) > 0)) return null                 // sin tope: no hay barra, solo el número
  const frac = Math.min(1, Math.max(0, Number(used || 0) / Number(max)))
  return { used: Number(used || 0), max: Number(max), pct: Math.round(frac * 100), level: frac >= 1 ? 'full' : frac >= WARN ? 'warn' : 'ok' }
}

/** null si no hay nada que mostrar (ningún subagente ha terminado aún). */
export function resumen(b) {
  if (!b) return null
  return { calls: barra(b.used, b.max), tokens: barra(b.tokens, b.maxTokens), tokensUsed: Number(b.tokens || 0), callsUsed: Number(b.used || 0) }
}

/** «12,3 k» para tokens. */
export const kTok = (n) => (Number(n) >= 1000 ? `${(Number(n) / 1000).toFixed(1).replace(/\.0$/, '')} k` : String(Number(n) || 0))
