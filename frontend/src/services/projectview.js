// UI-05: modelo puro de la pantalla de Proyectos. Sin DOM ni red: decide qué estado muestra cada sección y qué vacío útil toca.
// No modifica datos del proyecto (solo lee), así que no puede perder nada de lo guardado.

/** Orden de las secciones del inspector: de lo que más cambia el comportamiento a lo accesorio. */
export const SECTIONS = ['instr', 'ctx', 'mem', 'sched']

/** Grupos de ejecuciones, del que pide acción al que no. Mismos estados que devuelve /api/projects/{id}/runs. */
export const RUN_GROUPS = ['needs_approval', 'running', 'queued', 'error', 'done', 'idle']

const lleno = (s) => typeof s === 'string' && s.trim().length > 0

/** Resumen de un proyecto para la cabecera y para el estado de cada fila. */
export function summarize(project, { files = [], runs = [], memory } = {}) {
  const p = project || {}
  const mem = memory !== undefined ? memory : p.memory
  const bytes = (files || []).reduce((a, f) => a + (Number(f?.size) || 0), 0)
  const sched = p.schedule || {}
  return {
    conversations: Array.isArray(p.conversationIds) ? p.conversationIds.length : 0,
    files: (files || []).length,
    bytes,
    hasInstructions: lleno(p.instructions),
    hasMemory: lleno(mem),
    scheduled: !!sched.enabled,
    runsActive: (runs || []).filter(r => r?.status === 'running' || r?.status === 'queued' || r?.status === 'needs_approval').length,
    needsAttention: (runs || []).filter(r => r?.status === 'needs_approval' || r?.status === 'error').length,
  }
}

/** Estado de una sección: 'set' (tiene contenido), 'empty' (vacía, con sugerencia) o 'off'. Clave i18n del subtítulo incluida. */
export function sectionState(section, sum) {
  switch (section) {
    case 'instr': return sum.hasInstructions ? { state: 'set', sub: 'pj.st_instr_set' } : { state: 'empty', sub: 'pj.st_instr_none' }
    case 'ctx': return sum.files ? { state: 'set', sub: null, count: sum.files } : { state: 'empty', sub: 'pj.st_ctx_none' }
    case 'mem': return sum.hasMemory ? { state: 'set', sub: 'pj.st_mem_set' } : { state: 'empty', sub: 'pj.st_mem_none' }
    case 'sched': return sum.scheduled ? { state: 'set', sub: 'pj.st_sched_on' } : { state: 'off', sub: 'pj.st_sched_off' }
    default: return { state: 'empty', sub: null }
  }
}

/** Qué sección conviene abrir primero a un proyecto recién creado: la primera vacía importante. */
export function nextStep(sum) {
  if (!sum.hasInstructions) return 'instr'
  if (!sum.files) return 'ctx'
  return null
}

/** Agrupa las ejecuciones por estado, en el orden de RUN_GROUPS; ignora estados desconocidos sin romper. */
export function groupRuns(runs) {
  const out = []
  for (const g of RUN_GROUPS) {
    const items = (runs || []).filter(r => r?.status === g)
    if (items.length) out.push({ group: g, items })
  }
  return out
}

/** Tamaño legible: B / KB / MB (coincide con el que ya usaba la lista de archivos). */
export function fmtSize(n) {
  const v = Number(n) || 0
  if (v < 1024) return `${v} B`
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`
  return `${(v / 1024 / 1024).toFixed(1)} MB`
}

// ── Lote UI-C: lista de proyectos estilo Claude (buscar, ordenar, actividad) ─────────────────────────────────────────
const norm = (s) => String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')

/** Última actividad del proyecto: la conversación más reciente o, si no hay, su creación (ms; 0 si no se sabe). */
export function lastActivity(p, convs = []) {
  const ids = new Set(p?.conversationIds || [])
  const ts = convs.filter((c) => ids.has(c.id)).map((c) => new Date(c.updatedAt || c.createdAt || 0).getTime())
  const own = new Date(p?.updatedAt || p?.updated || p?.createdAt || p?.created || 0).getTime()
  return Math.max(0, ...ts.filter(Number.isFinite), Number.isFinite(own) ? own : 0)
}

/** Busca por nombre, descripción e instrucciones (sin acentos ni mayúsculas) y ordena por actividad o por nombre. */
export function listProjects(list, q = '', by = 'recent', convs = []) {
  const s = norm(q).trim()
  const out = (list || []).filter((p) => !s || [p.name, p.description, p.instructions].some((x) => norm(x).includes(s)))
  return by === 'name'
    ? [...out].sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' }))
    : [...out].sort((a, b) => lastActivity(b, convs) - lastActivity(a, convs))
}

/** Nombre válido para crear/renombrar: espacios colapsados, 1..80 caracteres; '' si no vale. */
export const projectName = (s) => String(s ?? '').split(/\s+/).filter(Boolean).join(' ').slice(0, 80)

// ── PMN-009: inspector de contexto («Qué recibirá la próxima tarea») y editor de instrucciones ───────────────────────────────
// Modelo puro (sin DOM ni red). Los datos vienen de POST /api/projects/{id}/context-preview y /instructions/analyze, que son de
// SOLO LECTURA: nada de aquí guarda ni activa nada. El texto de instrucciones es directriz, no política ejecutable.

/** Plantilla breve del editor (se inserta solo si el texto está vacío; nunca pisa lo escrito). */
export const INSTR_TEMPLATE = '## Objetivo\n\n## Criterios de entrega\n\n## Estilo\n\n## Verificación\n\n## Límites (nunca / sin mi aprobación)\n'

/** Texto resultante de pulsar «Insertar plantilla»: con contenido previo no cambia nada. */
export const applyTemplate = (cur) => (String(cur ?? '').trim() ? String(cur) : INSTR_TEMPLATE)

const LAYER_KEYS = ['security_policy', 'project_instructions', 'workspace_file', 'scoped_rules', 'user_global', 'imported_conventions', 'project_memory']
const REASON_KEYS = ['folder_untrusted', 'chat_no_carga_andromeda_md', 'solo_al_tocar_archivos_que_coinciden', 'duplicate_agents_md']

/** Clave i18n de una capa del contrato; las desconocidas se muestran con su id (nunca se rompe). */
export const layerKey = (layer) => (LAYER_KEYS.includes(layer) ? `pmn.layer_${layer}` : null)
export const reasonKey = (reason) => (REASON_KEYS.includes(reason) ? `pmn.reason_${reason}` : null)

/** Filas ordenadas por precedencia: estado (included | excluded | truncated), tokens y claves i18n. */
export function contextRows(preview) {
  const secs = Array.isArray(preview?.sections) ? preview.sections : []
  return [...secs].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99) || String(a.source).localeCompare(String(b.source)))
    .map((s) => ({
      key: `${s.layer}:${s.source}`, layer: s.layer, source: s.source, rank: s.rank,
      status: !s.included ? 'excluded' : s.truncated ? 'truncated' : 'included',
      tokens: Number(s.tokens) || 0, chars: Number(s.chars) || 0, dataOnly: !!s.data_only,
      layerKey: layerKey(s.layer), reasonKey: reasonKey(s.reason), reason: s.reason || '',
      text: typeof s.text === 'string' ? s.text : '', textHidden: !!s.text_hidden,
    }))
}

const WARN = { critical_restrictions_not_delivered: 'critical', conflicts: 'conflicts', grants_ignored: 'grants',
  stale_client_instructions: 'stale', over_budget: 'budget', truncated: 'truncated' }

/** Avisos del snapshot, con gravedad: 'critical' (una restricción no llega al modelo) > 'warn' > 'info'. Orden estable. */
export function contextWarnings(preview) {
  const w = Array.isArray(preview?.snapshot?.warnings) ? preview.snapshot.warnings : []
  const out = []
  for (const k of w) if (WARN[k]) out.push({ id: WARN[k], key: `pmn.warn_${WARN[k]}`, level: k === 'critical_restrictions_not_delivered' ? 'critical' : k === 'grants_ignored' ? 'info' : 'warn' })
  const orden = { critical: 0, warn: 1, info: 2 }
  return out.sort((a, b) => orden[a.level] - orden[b.level])
}

/** Tokens estimados de lo incluido en la próxima tarea (sin memoria: es dato, no instrucción). */
export const contextTokens = (preview) => contextRows(preview).filter((r) => r.status !== 'excluded' && !r.dataOnly).reduce((a, r) => a + r.tokens, 0)

/** Resumen del análisis del editor: conflicto de revisión primero (bloquea guardar a ciegas), luego límite y restricciones. */
export function analysisSummary(a) {
  const x = a || {}
  return {
    conflict: !!x.conflict, overLimit: !!x.over_limit, changed: !!x.changed,
    critical: Array.isArray(x.critical_lines) ? x.critical_lines.length : 0,
    conflicts: Array.isArray(x.conflicts) ? x.conflicts.length : 0,
    grants: Array.isArray(x.grants_ignored) ? x.grants_ignored.length : 0,
    suggested: Array.isArray(x.suggested_rules) ? x.suggested_rules : [],
    canSave: !x.conflict && !x.over_limit,
  }
}
