// agentTeam.js — reparto del orquestador de Andromeda Code: tarjetas de agentes a partir del estado del trabajo. Puro.

export const AGENTS = ['programador', 'explorador', 'planificador', 'revisor', 'investigador', 'verificador']
const OVER = new Set(['done', 'partial', 'failed', 'cancelled', 'skipped'])

export const isOver = (card) => OVER.has(card?.state)

/** Pasos de un agente, en orden. */
export const stepsOf = (steps, id) => (steps || []).filter(s => s.agent === id)

/** Lo que se guarda con el mensaje: sin el texto en vivo; lo que no llegó a acabar queda como cancelado. */
export function teamMeta(team) {
  return (team || []).slice(0, 16).map(a => ({ id: a.id, agent: a.agent, title: a.title, after: a.after || [], state: isOver(a) ? a.state : 'cancelled',
    ...(a.stop ? { stop: a.stop } : {}), ...(a.ms != null ? { ms: a.ms } : {}), ...(a.tokens ? { tokens: a.tokens } : {}),
    ...(a.report ? { report: String(a.report).slice(0, 4000) } : {}), ...(a.files?.length ? { files: a.files.slice(0, 60) } : {}) }))
}

/** ¿Se enseña el informe? Con un solo agente ya es la respuesta del chat: no se repite. */
export const showsReport = (team, card) => !!card?.report && (team || []).length > 1
