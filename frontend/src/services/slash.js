// CODE-02: lógica pura del compositor — comandos «/», menciones «@» y ayuda. Sin DOM ni red.
// Un comando solo reescribe texto o abre algo de la interfaz: nada aquí concede permisos.

/** Comandos que encajan con «/xx» (una palabra). Integrados antes que skills; por prefijo de nombre o alias. */
export function matchCommands(cmds, value, max = 8) {
  const m = /^\/([a-zA-Z0-9_-]*)$/.exec(value || '')
  if (!m) return []
  const q = m[1].toLowerCase()
  const hit = (c) => c.name.startsWith(q) || (c.aliases || []).some(a => a.startsWith(q))
  const rank = (c) => (c.source === 'mcp' ? 2 : c.source === 'skill' ? 1 : 0)
  return (cmds || []).filter(hit).sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name)).slice(0, max)
}

/** Si el texto es EXACTAMENTE «/accion» (o su alias), devuelve el comando de tipo acción; si no, null. */
export function actionOf(text, cmds) {
  const m = /^\s*\/([a-zA-Z][\w-]*)\s*$/.exec(text || '')
  if (!m) return null
  const n = m[1].toLowerCase()
  return (cmds || []).find(c => c.kind === 'action' && (c.name === n || (c.aliases || []).includes(n))) || null
}

/** I1: comandos de acción que llevan argumentos o los resuelve el servidor (meta, revisiones, recetas). null si no es uno de ellos. */
export function ccSlashOf(text) {
  const m = /^\s*\/(goal|code-review|simplify|security-review|run|verify)(?:\s+([\s\S]*))?$/i.exec(text || '')
  return m ? { name: m[1].toLowerCase(), args: (m[2] || '').trim() } : null
}

/** Token «@algo» justo antes del cursor: {start, query} o null. Se puede escribir ruta con / . - _ */
export function mentionAt(value, caret) {
  const before = String(value || '').slice(0, caret ?? String(value || '').length)
  const m = /(?:^|\s)@([\w./-]*)$/.exec(before)
  if (!m) return null
  return { start: before.length - m[1].length - 1, query: m[1] }
}

/** Sustituye el token por @ruta (entre comillas si lleva espacios) y deja un espacio detrás. Devuelve {value, caret}. */
export function applyMention(value, caret, path) {
  const tok = mentionAt(value, caret)
  if (!tok) return { value, caret }
  const ins = '@' + (/\s/.test(path) ? `"${path}"` : path) + ' '
  const end = caret ?? value.length
  return { value: value.slice(0, tok.start) + ins + value.slice(end), caret: tok.start + ins.length }
}

/** Texto de /help: una línea por comando, con alias y de dónde viene. */
export function helpText(cmds, { skillLabel = 'skill', aliasLabel = 'alias' } = {}) {
  return (cmds || []).map(c => {
    const al = (c.aliases || []).length ? ` (${aliasLabel}: ${c.aliases.map(a => '/' + a).join(', ')})` : ''
    const src = c.source === 'skill' ? ` [${skillLabel}]` : c.source === 'mcp' ? ' [MCP]' : ''
    return `/${c.name}${al}${src} — ${c.description}`
  }).join('\n')
}

// ── MCP-PROMPTS: un prompt de un servidor MCP se vuelca como BORRADOR en el compositor; nunca se envía solo. ──
// Un servidor no verificado (trusted === false) exige confirmar antes de pedir su prompt (el backend lo vuelve a exigir).

/** ¿Es un comando que viene de un prompt MCP? */
export const isMcpPrompt = (c) => !!c && c.kind === 'mcp_prompt' && c.source === 'mcp'

/** Valores iniciales del formulario: un campo de texto vacío por argumento declarado. */
export function mcpInitialValues(cmd) {
  return Object.fromEntries((cmd?.arguments || []).map(a => [a.name, '']))
}

/** Nombres de los argumentos obligatorios que aún están vacíos. */
export function mcpMissing(cmd, values) {
  return (cmd?.arguments || []).filter(a => a.required && !String(values?.[a.name] ?? '').trim()).map(a => a.name)
}

/** ¿Se puede pedir ya? Obligatorios rellenos y, si el servidor no es de confianza, confirmación marcada. */
export function mcpCanSubmit(cmd, values, ack) {
  return isMcpPrompt(cmd) && mcpMissing(cmd, values).length === 0 && (cmd.trusted === true || ack === true)
}

/** Cuerpo de POST /api/mcp/prompts/get: solo los argumentos con valor. */
export function mcpRequestBody(cmd, values, ack) {
  const args = {}
  for (const a of cmd.arguments || []) { const v = String(values?.[a.name] ?? ''); if (v.trim()) args[a.name] = v }
  const body = { server: cmd.server, name: cmd.prompt, arguments: args }
  if (cmd.trusted !== true && ack === true) body.acknowledge_untrusted = true
  return body
}

/** Texto que va al compositor (editable). Vacío si la respuesta no trae borrador. */
export function mcpDraftText(resp) {
  const t = resp && resp.draft && typeof resp.draft.text === 'string' ? resp.draft.text : ''
  return t
}
