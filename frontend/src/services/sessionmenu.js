// sessionmenu.js — menú de sesión (CODE-09): modelo de datos y reglas puras, probadas con node --test.
//
// Campos de una sesión (conversación de Code) que añade este módulo, todos opcionales y compatibles con lo que ya hay guardado:
//   title · archived · archivedAt · purgeAfter · origin {conv, title, index} · forkPoint (índice del último mensaje copiado)
//   · view ('normal' | 'reasoning' | 'detailed') · outputStyle (id de estilo; solo cambia el TONO, nunca los permisos).
import { isPluginStyle, isFileStyle, resolveStyle } from './pluginstyles.js'
export const VIEWS = ['normal', 'reasoning', 'detailed']
export const OUTPUT_STYLES = ['normal', 'concise', 'explanatory', 'formal', 'friendly', 'tutor']
export const RETENTION_DAYS = 30
const DAY = 86400000

export const normalizeView = (v) => (VIEWS.includes(v) ? v : 'normal')
/** Estilos propios o de plugin (`plug-…`, ECO-07): un id de plugin válido se conserva; si ya no está aprobado, `styleFields` lo manda como «normal». */
export const normalizeStyle = (s) => (OUTPUT_STYLES.includes(s) || isPluginStyle(s) || isFileStyle(s) ? s : 'normal')

/** Vista efectiva: «razonamiento» solo existe si el modelo lo expuso en algún mensaje; si no, se cae a normal. */
export function effectiveView(view, messages) {
  const v = normalizeView(view)
  if (v === 'normal') return v
  const exposed = (messages || []).some(m => m?.metadata?.thinking)
  return v === 'reasoning' && !exposed ? 'normal' : v
}

/** Qué estilo se manda al servidor: el de la sesión manda sobre el global. Solo `response_style`/`style_custom`: nada de permisos. */
export function styleFields(conv, globalStyle, globalCustom, approved = null) {
  const raw = conv?.outputStyle ? normalizeStyle(conv.outputStyle) : (globalStyle || 'normal')
  const s = raw === 'custom' ? raw : resolveStyle(raw, approved, OUTPUT_STYLES)
  return { response_style: s, style_custom: s === 'custom' ? (globalCustom || null) : null }
}

/**
 * Bifurca `conv` hasta el mensaje `index` (incluido). `messages` ya vienen REDACTADOS por el servidor.
 * La sesión nueva tiene su propia carpeta ELEGIDA a propósito (`folderId`): nunca hereda ni comparte el worktree en silencio.
 * No copia ramas ocultas ni los puntos de control de código (pertenecen a la sesión original).
 */
export function buildFork(conv, index, messages, { folderId, id, now, title }) {
  if (!conv || !Number.isInteger(index) || index < 0 || index >= (conv.messages || []).length) throw new Error('fork_bad_index')
  if (conv.kind === 'code' && !folderId) throw new Error('fork_needs_folder')
  const copied = (messages || []).slice(0, index + 1).map((m) => {
    const { branches: _b, ...rest } = m
    const meta = rest.metadata ? (({ agent_cp: _cp, ...mm }) => mm)(rest.metadata) : undefined
    return { ...rest, ...(meta ? { metadata: meta } : {}) }
  })
  const { archived: _a, archivedAt: _at, purgeAfter: _p, favorite: _f, id: _id, ...rest } = conv
  return {
    ...rest, id, title: title || `↳ ${conv.title || ''}`.trim(), createdAt: new Date(now).toISOString(), messages: copied,
    origin: { conv: conv.id, title: conv.title || '', index }, forkPoint: index,
    ...(conv.kind === 'code' ? { code: { ...(conv.code || {}), folderId } } : {}),
  }
}

/** Archivar: se conserva `retentionDays` días antes de poder limpiarse. NUNCA toca el worktree. */
export function archive(conv, now, retentionDays = RETENTION_DAYS) {
  return { ...conv, archived: true, archivedAt: now, purgeAfter: now + retentionDays * DAY }
}
export function unarchive(conv) {
  const { archived: _a, archivedAt: _at, purgeAfter: _p, ...rest } = conv
  return rest
}
/** Sesiones archivadas cuyo plazo ya pasó (solo el registro de la conversación; los archivos y worktrees no se tocan). */
export const expired = (convs, now) => (convs || []).filter(c => c.archived && c.purgeAfter && c.purgeAfter <= now)
export const visible = (convs) => (convs || []).filter(c => !c.archived)

/** Aviso previo a archivar: hay cambios sin guardar en la carpeta (git) → hay que confirmar. */
export function archiveWarning(status) {
  const files = status && status.repo ? (status.files || []) : []
  return { needsConfirm: files.length > 0, count: files.length }
}

/** Mensajes que se muestran al borrar la sesión: se dice qué NO se borra (carpeta/worktree y puntos de control). */
export function deleteKeepsWorktree() { return true }

/** Opciones del menú: «Abrir en» solo con carpeta de Code; bifurcar solo con mensajes. */
export function menuItems(conv, pluginStyleIds = []) {
  const hasFolder = !!conv?.code?.folderId
  const hasMsgs = (conv?.messages || []).length > 0
  return [
    { id: 'open', sub: ['default', 'reveal', 'vscode'], disabled: !hasFolder },
    { id: 'rename' },
    { id: 'fork', disabled: !hasMsgs },
    { id: 'transcript', disabled: !hasMsgs },
    { id: 'view', sub: [...VIEWS] },
    { id: 'style', sub: [...OUTPUT_STYLES, ...pluginStyleIds.filter(isPluginStyle)] },
    { id: 'archive', disabled: !!conv?.archived },
    { id: 'delete', danger: true },
  ]
}
