/**
 * codeMode.js — Lógica pura del modo «Andromeda Code»: opciones del trabajo y clasificación de líneas de un diff.
 * El modo solo cambia DÓNDE trabaja el agente (una carpeta registrada) y con qué límites; los permisos los sigue
 * decidiendo el servidor.
 */
import { envProfileOption } from '../services/envProfiles.js'

export const PERMISSION_MODES = ['ask', 'accept_edits', 'auto', 'plan']

/** Opciones extra del cuerpo de /api/agent/jobs. Sin Code activo o sin carpeta no se añade nada. */
export function codeJobOptions(cfg) {
  if (!cfg || !cfg.on || !cfg.folderId) return {}
  const pm = PERMISSION_MODES.includes(cfg.permission) ? cfg.permission : 'ask'
  const out = { folder_id: cfg.folderId, permission_mode: pm === 'plan' ? 'ask' : pm, mode: pm === 'plan' ? 'plan' : 'act' }
  if (pm !== 'plan') out.enable_run_command = true            // sin esto el agente no podía pasar las pruebas ni compilar; cada comando se pregunta igual
  if (pm !== 'plan' && cfg.agents !== false) out.orchestrate = true   // el chat principal reparte la petición entre agentes
  if (cfg.profile) out.profile = cfg.profile
  if (cfg.projectMcp) out.project_mcp = true
  Object.assign(out, envProfileOption(cfg))                   // perfil de entorno de la sesión (si no, el predeterminado de la carpeta)
  return out
}

/** Tipo de cada línea de un diff unificado, para colorear. */
export function diffLines(text) {
  return String(text || '').split('\n').filter((l, i, a) => !(i === a.length - 1 && l === '')).map((l) => {
    let kind = 'ctx'
    if (l.startsWith('+++') || l.startsWith('---')) kind = 'file'
    else if (l.startsWith('@@')) kind = 'hunk'
    else if (l.startsWith('+')) kind = 'add'
    else if (l.startsWith('-')) kind = 'del'
    return { kind, text: l }
  })
}

/** Resumen +N −M de un diff. */
export function diffStat(text) {
  let add = 0, del = 0
  for (const l of diffLines(text)) { if (l.kind === 'add') add++; else if (l.kind === 'del') del++ }
  return { add, del }
}

const WT_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$/
/** Mismo criterio que el servidor para el nombre de un worktree (la comprobación real sigue siendo la del servidor). */
export function validWorktreeName(name) {
  const n = String(name || '')
  return WT_NAME.test(n) && !n.includes('..') && !n.endsWith('.lock')
}

/** Historial del terminal: sin repetir el último, más reciente al final, con tope. */
export function pushHistory(list, cmd, max = 50) {
  const c = String(cmd || '').trim()
  if (!c) return list
  const base = list[list.length - 1] === c ? list : [...list, c]
  return base.slice(-max)
}

/** Navega el historial con ↑/↓. `idx` es la posición actual (-1 = línea nueva). Devuelve { idx, text }. */
export function historyStep(list, idx, dir) {
  if (!list.length) return { idx: -1, text: '' }
  let i = idx === -1 ? (dir < 0 ? list.length - 1 : -1) : idx + dir
  if (i < 0 && idx !== -1) i = 0
  if (i >= list.length) return { idx: -1, text: '' }
  return { idx: i, text: i === -1 ? '' : list[i] }
}

/** Texto del editor de MCP → objeto. No valida el contenido de cada servidor: eso lo hace el servidor. */
export function parseMcpText(text) {
  const t = String(text || '').trim()
  if (!t) return { ok: true, cfg: { servers: {} } }
  let cfg
  try { cfg = JSON.parse(t) } catch (e) { return { ok: false, error: `JSON: ${e.message}` } }
  if (!cfg || typeof cfg !== 'object' || Array.isArray(cfg) || !cfg.servers || typeof cfg.servers !== 'object' || Array.isArray(cfg.servers)) {
    return { ok: false, error: 'se espera {"servers": {"nombre": {"command": [...]}}}' }
  }
  return { ok: true, cfg }
}

/** Selector de carpeta: ventana nativa de la app de escritorio si existe; si no, el respaldo del servidor. null = cancelado o sin selector. */
export async function pickFolder(win = (typeof window !== 'undefined' ? window : {}), post = null) {
  try {
    const api = win.pywebview && win.pywebview.api
    if (api && typeof api.pick_folder === 'function') {
      const p = await api.pick_folder()
      return p ? { path: String(p), error: '' } : { path: null, error: '' }
    }
  } catch { /* cae al respaldo */ }
  if (!post) return { path: null, error: '' }
  try {
    const r = await post('/api/code/pick-folder')
    return { path: r.path || null, error: r.error || '' }
  } catch (e) { return { path: null, error: String((e && e.message) || e) } }
}
