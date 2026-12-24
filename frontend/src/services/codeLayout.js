/**
 * codeLayout.js — UX-001: lógica pura del layout de Andromeda Code (tres columnas, como Claude Code).
 *   izquierda: sesiones de Code filtrables y agrupables por proyecto (carpeta) o estado;
 *   centro: la conversación (mín. 480 px) con un único estado vacío;
 *   derecha: paneles con pestañas que solo aparecen cuando tienen contenido (o el usuario los abre), plegables y redimensionables.
 * Sin dependencias de Solid ni del DOM: se prueba con node --test.
 */

// Pestañas del panel derecho, en el orden del maestro: Revisión/Diff, Terminal, Vista previa, Archivos, Tareas, Plan (+ Git y MCP de antes)
export const PANEL_TABS = ['changes', 'terminal', 'preview', 'files', 'tasks', 'plan', 'git', 'mcp', 'envs', 'run', 'threads', 'agents', 'context']

// Icono de Icon.jsx por panel
export const PANE_ICON = {
  changes: 'diff', terminal: 'terminal', preview: 'globe', files: 'folder', tasks: 'list', plan: 'plan', git: 'branch', mcp: 'plug', envs: 'monitor', run: 'play', threads: 'comment', agents: 'sparkle', context: 'book',
}
// Paneles que tienen sentido sin carpeta de trabajo (el resto la necesita)
export const PANES_NO_FOLDER = ['terminal', 'preview', 'envs', 'run', 'context']

export const PANEL_MIN = 300
export const PANEL_MAX = 760
export const PANEL_DEFAULT = 380
export const LAUNCHER_W = 300       // lateral desplegado sin ningún panel elegido: solo la lista
export const CHAT_MIN = 480          // la conversación nunca baja de aquí
export const SESSIONS_W = 232        // columna de sesiones (se oculta si no cabe con el chat mínimo y el panel)

/**
 * Qué pestañas tienen contenido ahora. `pinned` son las que el usuario abrió a mano (Archivos, Git, Terminal…).
 * Sin carpeta no hay panel: el único estado vacío es el del centro.
 */
export function visibleTabs(s = {}) {
  const pinned = new Set(s.pinned || [])
  const dismissed = new Set(s.dismissed || [])
  if (!s.folderId) return PANEL_TABS.filter(k => PANES_NO_FOLDER.includes(k) && pinned.has(k))
  const tiene = {
    changes: (s.checkpoints || 0) > 0 || s.selected != null,
    terminal: (s.background || 0) > 0,
    preview: (s.ports || 0) > 0,
    files: false,
    tasks: !!s.running || (s.tasks || 0) > 0,
    plan: (s.plan || 0) > 0,
    git: false,
    mcp: false,
    envs: false,
    run: false,
    context: false,
    threads: (s.threads || 0) > 0,        // HILOS-CODE: se abre sola cuando un hilo te necesita
  }
  // Un panel que se abre solo (cambios, tareas…) y el usuario cerró no vuelve hasta que lo abra él
  return PANEL_TABS.filter(k => pinned.has(k) || (tiene[k] && !dismissed.has(k)))
}

/** La pestaña activa: la elegida si sigue visible; si no, la primera visible (o null: panel plegado en raíl). */
export function activeTab(current, visibles) {
  if (current && visibles.includes(current)) return current
  return visibles[0] || null
}

/** Navegación por teclado del tablist (patrón ARIA «tabs», activación automática). Devuelve el índice nuevo o null. */
export function tabKeyNav(key, idx, n) {
  if (!n) return null
  if (key === 'ArrowRight' || key === 'ArrowDown') return (idx + 1) % n
  if (key === 'ArrowLeft' || key === 'ArrowUp') return (idx - 1 + n) % n
  if (key === 'Home') return 0
  if (key === 'End') return n - 1
  return null
}

/** Ancho del panel derecho limitado: entre PANEL_MIN y PANEL_MAX, y sin dejar el chat por debajo de CHAT_MIN. */
export function clampPanel(px, viewport = Infinity, sessions = 0) {
  const tope = Math.min(PANEL_MAX, Number.isFinite(viewport) ? viewport - sessions - CHAT_MIN : PANEL_MAX)
  const v = Number.isFinite(+px) ? Math.round(+px) : PANEL_DEFAULT
  return Math.max(PANEL_MIN, Math.min(Math.max(PANEL_MIN, tope), v))
}

/** Arrastre del separador (a la izquierda del panel): mover el ratón a la izquierda ensancha el panel. */
export function dragWidth(startWidth, startX, x, viewport, sessions) {
  return clampPanel(startWidth + (startX - x), viewport, sessions)
}

/** Teclado sobre el separador (role=separator): flechas de 16 px, Mayús de 64; Inicio/Fin a los extremos. */
export function keyWidth(key, width, shift = false, viewport = Infinity, sessions = 0) {
  const paso = shift ? 64 : 16
  if (key === 'ArrowLeft') return clampPanel(width + paso, viewport, sessions)
  if (key === 'ArrowRight') return clampPanel(width - paso, viewport, sessions)
  if (key === 'Home') return clampPanel(PANEL_MAX, viewport, sessions)
  if (key === 'End') return clampPanel(PANEL_MIN, viewport, sessions)
  return null
}

/** ¿Cabe la columna de sesiones? Solo si quedan CHAT_MIN px para la conversación con el panel abierto. */
export function showSessions(viewport, panel = 0, wanted = true) {
  return !!wanted && viewport - panel - SESSIONS_W >= CHAT_MIN
}

/** Estado de una sesión de Code para agruparlas: en curso, con cambios por revisar, o al día. */
export function sessionStatus(conv, { activeId = null, running = false, pendingIds = [] } = {}) {
  if (conv.id === activeId && running) return 'running'
  if ((pendingIds || []).includes(conv.id)) return 'review'
  return 'idle'
}

const ORDEN_ESTADO = ['running', 'review', 'idle']

/**
 * Sesiones de Code filtradas por texto (título o carpeta, sin tildes) y agrupadas por proyecto (carpeta) o estado.
 * Devuelve [{key, label, items:[conv]}] con los grupos y sus elementos ordenados (lo más reciente primero).
 */
export function groupSessions(convs, { by = 'project', query = '', folders = [], ...st } = {}) {
  const fold = (x) => String(x || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
  const q = fold(query).trim()
  const nombre = new Map((folders || []).map(f => [f.id, f.name || f.path || f.id]))
  const carpeta = (c) => nombre.get(c.code?.folderId) || ''
  const lista = (convs || []).filter(c => !c.archived && (!q || fold(c.title).includes(q) || fold(carpeta(c)).includes(q)))
  const grupos = new Map()
  for (const c of lista) {
    const key = by === 'status' ? sessionStatus(c, st) : (c.code?.folderId || '')
    if (!grupos.has(key)) grupos.set(key, { key, label: by === 'status' ? key : (carpeta(c) || ''), items: [] })
    grupos.get(key).items.push(c)
  }
  const reciente = (c) => { const v = c.updatedAt || c.updated || c.createdAt || 0; return typeof v === 'number' ? v : (Date.parse(v) || 0) }
  const out = [...grupos.values()]
  for (const g of out) g.items.sort((a, b) => reciente(b) - reciente(a))
  if (by === 'status') out.sort((a, b) => ORDEN_ESTADO.indexOf(a.key) - ORDEN_ESTADO.indexOf(b.key))
  else out.sort((a, b) => (a.key === '') - (b.key === '') || a.label.localeCompare(b.label))
  return out
}

/** Clave estable de un comentario de línea: archivo, bloque y línea. */
export const commentKey = (path, hunk, line) => `${path}#${hunk ?? 'f'}:${line}`

/**
 * Comentarios por línea del diff → un único mensaje para el agente. Cada comentario cita la línea («+»/«−»/« ») y su
 * número dentro del bloque, agrupados por archivo. Los vacíos se descartan. Devuelve '' si no queda ninguno.
 */
export function commentsMessage(comments, intro = 'Revisión del diff, comentarios por línea:') {
  const validos = (comments || []).filter(c => String(c?.text || '').trim())
  if (!validos.length) return ''
  const porArchivo = new Map()
  for (const c of validos) {
    if (!porArchivo.has(c.path)) porArchivo.set(c.path, [])
    porArchivo.get(c.path).push(c)
  }
  const signo = (k) => (k === 'add' ? '+' : k === 'del' ? '−' : ' ')
  const partes = [intro]
  for (const [path, cs] of porArchivo) {
    partes.push('', `${path}:`)
    for (const c of cs.sort((a, b) => (a.hunk ?? -1) - (b.hunk ?? -1) || a.line - b.line)) {
      const donde = c.hunk != null ? `bloque ${c.hunk + 1}, línea ${c.line + 1}` : `línea ${c.line + 1}`
      partes.push(`- ${donde}: \`${signo(c.kind)}${String(c.code || '').slice(0, 160)}\``, `  ${String(c.text).trim()}`)
    }
  }
  return partes.join('\n')
}

/** Ancho útil para el panel dentro del área de Code (no de la ventana: la barra lateral de la app también ocupa). */
export function panelWidthFor(px, container) {
  return clampPanel(px, Number.isFinite(+container) && +container > 0 ? +container : Infinity, 0)
}

/** Cierra un panel (la X de su cabecera). */
export function closePane(state, k) {
  return { pinned: (state.pinned || []).filter(x => x !== k), dismissed: [...new Set([...(state.dismissed || []), k])], tab: state.tab === k ? null : state.tab }
}

const TEMP_RE = [/^\/private\/var\/folders\//, /^\/var\/folders\//, /^\/tmp\//, /^\/private\/tmp\//, /\\AppData\\Local\\Temp\\/i]

/** ¿Es una carpeta temporal o de autopruebas? No se ofrece como «reciente». */
export function isTempFolder(f) {
  const path = String(f?.path || '')
  const name = String(f?.name || path.split(/[\\/]/).filter(Boolean).pop() || '')
  return TEMP_RE.some(r => r.test(path)) || /^andromeda-selftest/i.test(name) || /^pytest-/.test(name)
}

/** Ruta legible: el directorio personal como «~». `home` lo da el backend; si no, se deduce de /Users/x o /home/x. */
export function tildePath(path, home = '') {
  const p = String(path || '')
  const h = String(home || '').replace(/[\\/]+$/, '')
  if (h && (p === h || p.startsWith(h + '/') || p.startsWith(h + '\\'))) return '~' + p.slice(h.length)
  const m = p.match(/^(\/Users\/[^/]+|\/home\/[^/]+)(\/.*)?$/)
  return m ? '~' + (m[2] || '') : p
}

/** Carpetas recientes para el estado vacío: sin temporales, existentes primero, como mucho `n`. */
export function recentFolders(folders, n = 5) {
  const ok = (folders || []).filter(f => f && !isTempFolder(f))
  return [...ok.filter(f => f.exists !== false), ...ok.filter(f => f.exists === false)].slice(0, n)
}

/* ── UI-A: cabecera del panel derecho «tipo Claude» y estado de la carpeta ───────────────────────────────── */

/** Ancho estimado (px) de una pestaña: icono 14 + gap 6 + relleno 16 + texto (~7 px por carácter a 12.5 px). */
export function tabWidth(label) {
  return 36 + Math.ceil(String(label || '').length * 7)
}

/**
 * Qué pestañas caben en la cabecera y cuáles van al menú «⋯» (nunca se encogen ni se solapan).
 * `avail` es el ancho libre para las pestañas; `reserve` lo que ocupa el botón de desbordamiento si hace falta.
 * La pestaña activa siempre se ve: si no cabía, sustituye a la última visible. Devuelve {shown, overflow}.
 */
export function fitTabs(keys, current, avail, widthOf = tabWidth, reserve = 32) {
  const ks = [...(keys || [])]
  const total = ks.reduce((a, k) => a + widthOf(k) + 2, 0)
  if (!Number.isFinite(+avail) || total <= avail) return { shown: ks, overflow: [] }
  const shown = []
  let used = reserve
  for (const k of ks) {
    if (used + widthOf(k) + 2 > avail) break
    shown.push(k); used += widthOf(k) + 2
  }
  if (current && ks.includes(current) && !shown.includes(current)) {
    while (shown.length && used + widthOf(current) + 2 > avail) used -= widthOf(shown.pop()) + 2
    shown.push(current)
  }
  if (!shown.length && ks.length) shown.push(current && ks.includes(current) ? current : ks[0])
  return { shown, overflow: ks.filter(k => !shown.includes(k)) }
}

/** Paneles que se pueden abrir desde «+» (los que aún no están abiertos), en el orden de PANEL_TABS. */
export function addablePanes(visible, folderId) {
  const v = new Set(visible || [])
  return PANEL_TABS.filter(k => !v.has(k) && (folderId || PANES_NO_FOLDER.includes(k)))
}

/**
 * Estado de la carpeta de la sesión para el centro de Code: 'none' (sin elegir), 'gone' (ya no existe o es una carpeta
 * temporal/de autopruebas que quedó registrada: se pide elegir otra, nunca se trabaja ahí) o 'ready'.
 */
export function folderState(folder) {
  if (!folder) return 'none'
  if (folder.exists === false || folder.missing === true || /^andromeda-selftest/i.test(folder.name || '')) return 'gone'
  return 'ready'
}
