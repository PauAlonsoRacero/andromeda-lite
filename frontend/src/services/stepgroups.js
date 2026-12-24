// UX-007 / UX-008: agrupación de pasos para la interfaz. Puro (sin Solid) para poder probarlo con node --test.
//
// Panel de Progreso (UX-007): pasos consecutivos del mismo tipo y objetivo → una fila «Escribir index.html ×3» con estado
// agregado. Un éxito tras una incidencia conserva el aviso (`incident`); un fallo no resuelto (el último intento falla)
// deja la fila en fallo. Los pasos sin texto ni objetivo se funden con el siguiente.
//
// Pasos del chat (UX-008): mismas reglas con el contrato HAR-A12 (`group_key`, `kind: marker|tool|thinking`, `phase`);
// los marcadores nunca se agrupan ni se despliegan. Eventos antiguos sin esos campos: se agrupa por nombre + objetivo.

const OK = new Set(['hecho', 'done', 'ok', 'end'])
const BAD = new Set(['fallido', 'failed', 'error', 'fail'])

/** Clave de agrupación de un paso: `group_key` del contrato si viene; si no, el texto sin el sufijo «(n)». */
export function stepKey(s) {
  if (!s) return ''
  if (s.group_key) return String(s.group_key)
  if (s.kind === 'marker') return ''                         // un marcador nunca se agrupa
  const base = String(s.text ?? s.label ?? '').replace(/\s*\(\d+\)\s*$/, '').trim()
  return base ? `${s.tool || s.name || ''}|${base}` : ''
}

const vecesDe = (s) => { const m = /\((\d+)\)\s*$/.exec(String(s.text ?? '')); return m ? Number(m[1]) : 1 }
const vacio = (s) => !String(s.text ?? s.label ?? '').trim() && !s.file && !s.href && !s.target

/** Estado agregado de un grupo: el del último intento; si hubo fallos antes y el último va bien, `incident`. */
export function aggregate(items) {
  const last = items[items.length - 1]
  const status = last?.status ?? last?.phase
  const fallos = items.filter(i => BAD.has(i.status ?? i.phase)).length
  return { status, incident: fallos > 0 && OK.has(status), failed: BAD.has(status), failures: fallos }
}

/** Agrupa pasos consecutivos con la misma clave. Devuelve [{id, key, items, count, status, incident, failed, failures}]. */
export function exactGroups(steps) {
  return groupSteps(steps, s => s.actionKey || '')
}

export function groupSteps(steps, keyFor = stepKey) {
  const out = []
  let pendientes = []                                        // pasos vacíos que esperan al siguiente
  for (const s of steps || []) {
    if (vacio(s) && s.kind !== 'marker') { pendientes.push(s); continue }
    const key = keyFor(s)
    const last = out[out.length - 1]
    if (key && last && last.key === key) last.items.push(...pendientes, s)
    else out.push({ id: `g-${(pendientes[0] || s).id ?? out.length}`, key, items: [...pendientes, s] })
    pendientes = []
  }
  if (pendientes.length) {                                   // vacíos al final: se pegan al último grupo (o forman uno)
    if (out.length) out[out.length - 1].items.push(...pendientes)
    else out.push({ id: `g-${pendientes[0].id ?? 0}`, key: '', items: pendientes })
  }
  return out.map(g => ({ ...g, count: g.items.reduce((n, s) => n + (vacio(s) ? 0 : vecesDe(s)), 0) || g.items.length, ...aggregate(g.items) }))
}

/** Texto de la fila agrupada: el texto común y «×n» si hay más de un intento. */
export function groupLabel(g) {
  const s = g.items.find(i => !vacio(i)) || g.items[0] || {}
  const base = String(s.text ?? s.label ?? '').replace(/\s*\(\d+\)\s*$/, '').trim()
  return g.count > 1 ? `${base} ×${g.count}` : base
}

// ── Estado plegado/desplegado por grupo, guardado por sesión (sessionStorage) ──────────────────────────────────────
const CLAVE = 'andromeda_step_groups_open'
export function loadOpenGroups(store = globalThis.sessionStorage) {
  try { return new Set(JSON.parse(store?.getItem(CLAVE) || '[]')) } catch { return new Set() }
}
export function toggleOpenGroup(open, id, store = globalThis.sessionStorage) {
  const next = new Set(open)
  next.has(id) ? next.delete(id) : next.add(id)
  try { store?.setItem(CLAVE, JSON.stringify([...next].slice(-200))) } catch { /* sin almacenamiento */ }
  return next
}

/** Ruta legible: relativa al workspace y nunca con el HOME absoluto (UX-008). */
export function displayPath(p, root = '') {
  let s = String(p ?? '')
  if (root && s.startsWith(root)) s = s.slice(root.length).replace(/^[/\\]+/, '')
  return s.replace(/^\/(Users|home)\/[^/]+\//, '~/').replace(/^[A-Za-z]:\\Users\\[^\\]+\\/, '~\\')
}

// ── UX-008: pasos del chat ──────────────────────────────────────────────────────────────────────────────────────────
const ACCION = {
  read_file: 'read', list_dir: 'read', find_files: 'read', search_files: 'read', read_document: 'read', leer_documento: 'read',
  write_file: 'write', create_document: 'write', create_presentation: 'write', edit_file: 'edit', edit_document: 'edit', apply_patch: 'edit',
  copy: 'edit', move: 'edit', delete: 'delete', run_command: 'run', web_search: 'search', fetch_url: 'open',
  memory_write: 'mem', memory_edit: 'mem', memory_forget: 'mem', memory_read: 'mem', memory_search: 'mem',
}
export const isMarker = (s) => !!(s && (s.marker || s.kind === 'marker' || s.step_kind === 'marker'))

/** Clave de agrupación de un paso del chat: `group_key` (HAR-A12) o, en eventos antiguos, la acción de la herramienta. */
export function chatKey(s) {
  if (!s || isMarker(s)) return ''
  if (!s.name || !s.args || !Object.keys(s.args).length) return ''
  return JSON.stringify([s.name, s.args, s.target, s.phase, s.ok])
}

/** Agrupa acciones consecutivas con la misma clave («Leyó 3 archivos»); marcadores y pasos sueltos quedan como están. */
export function groupChatSteps(steps) {
  const out = []
  for (const s of steps || []) {
    const k = chatKey(s)
    const last = out[out.length - 1]
    if (k && last && last.key === k) last.items.push(s)
    else out.push({ id: `c-${s.step_id ?? s.n ?? out.length}`, key: k, marker: isMarker(s), items: [s] })
  }
  return out.map(g => ({ ...g, ok: g.items.every(i => i.ok !== false), failures: g.items.filter(i => i.ok === false).length,
    ms: g.items.reduce((n, i) => n + (Number(i.ms) || 0), 0) || null }))
}

/** Etiqueta humana: `label_key` del contrato si viene; si no, plantilla por acción («Creó index.html»). `t` = traductor. */
export function chatLabel(s, t, root = '') {
  const tr = (k, args = {}) => Object.entries(args).reduce((txt, [a, v]) => txt.replaceAll(`{${a}}`, String(v)), t(k))
  if (s?.label_key) return tr(s.label_key, s.label_args || {})
  const a = s?.args || {}
  const objetivo = a.path || a.file || a.url || a.query || a.pattern || a.command || a.name || a.doc || ''
  const x = ['read', 'write', 'edit', 'delete'].includes(ACCION[s?.name]) ? displayPath(objetivo, root).split(/[/\\]/).pop() : displayPath(objetivo, root)
  const accion = ACCION[s?.name]
  if (s?.ok === false && ['write', 'edit', 'delete'].includes(accion)) return tr('ag.did_not', { x: String(x).slice(0, 60) })   // denegado o fallido: no decir «Editó»
  return accion ? tr(`ag.did_${accion}`, { x: String(x).slice(0, 60) }) : tr('ag.did_tool', { x: s?.name || '' })
}

/** Etiqueta de un grupo: la del paso si es uno; si son varios, «<acción> ×n». */
export function chatGroupLabel(g, t, root = '') {
  if (g.items.length === 1) return chatLabel(g.items[0], t, root)
  const accion = ACCION[g.items[0]?.name]
  return accion ? t(`ag.did_${accion}_n`).replace('{n}', g.items.length) : `${g.items[0]?.name} ×${g.items.length}`
}

/** Entrada real del paso para el detalle (N2): código, diff, comando o URL. null si no hay nada que enseñar. */
export function chatInput(s) {
  if (s?.input) return s.input                               // contrato HAR-A12: {lang, code|diff}
  const a = s?.args || {}
  switch (s?.name) {
    case 'write_file': return a.content != null ? { kind: 'code', lang: String(a.path || '').split('.').pop(), code: String(a.content) } : null
    case 'edit_file': {
      const antes = a.find ?? a.old_string, despues = a.replace ?? a.new_string
      return antes != null || despues != null
        ? { kind: 'diff', diff: [...String(antes ?? '').split('\n').map(l => '- ' + l), ...(despues ? String(despues).split('\n').map(l => '+ ' + l) : [])].join('\n') } : null
    }
    case 'apply_patch': return a.patch ? { kind: 'diff', diff: String(a.patch) } : null
    case 'run_command': return a.command ? { kind: 'code', lang: 'sh', code: String(a.command) } : null
    case 'web_search': return a.query ? { kind: 'query', code: String(a.query) } : null
    case 'fetch_url': return a.url ? { kind: 'url', code: String(a.url), untrusted: true } : null
    default: return Object.keys(a).length ? { kind: 'code', lang: 'json', code: JSON.stringify(a, null, 2) } : null
  }
}

/** «+3 −1» de una edición o un archivo escrito; null si el paso no cambia líneas. */
export function chatStat(s) {
  if (s?.ok === false) return null
  if (s?.name === 'write_file' && s.args?.content != null) return { add: String(s.args.content).replace(/\n$/, '').split('\n').length, del: 0 }
  if (s?.name !== 'edit_file' && s?.name !== 'apply_patch') return null
  const lines = String(chatInput(s)?.diff || '').split('\n')
  const add = lines.filter(l => l.startsWith('+') && !l.startsWith('+++')).length, del = lines.filter(l => l.startsWith('-') && !l.startsWith('---')).length
  return add || del ? { add, del } : null
}

/** Recorta un resultado largo: {text, cut}. */
export function clip(text, max = 600) {
  const s = String(text ?? '')
  return s.length > max ? { text: s.slice(0, max) + '…', cut: true } : { text: s, cut: false }
}

// ── UX-008: modos de vista (Ajustes → Chat y Ctrl+O) ─────────────────────────────────────────────────────────────────
export const VIEW_MODES = ['normal', 'thinking', 'verbose', 'summary']
export const nextViewMode = (m) => VIEW_MODES[(VIEW_MODES.indexOf(m) + 1) % VIEW_MODES.length]

/** UX-001: ruta con elipsis CENTRAL («/Users/…/proyecto/src»): conserva el principio y la carpeta final, que es lo que se
 *  reconoce. Sin HOME absoluto (displayPath). `max` en caracteres. */
export function middleEllipsis(path, max = 42) {
  const s = displayPath(path)
  if (s.length <= max) return s
  const fin = Math.ceil((max - 1) * 0.6), ini = max - 1 - fin
  return s.slice(0, ini) + '…' + s.slice(s.length - fin)
}

// ── UX-007/UX-008: «Ir al paso», reintentar y resaltado ligero ─────────────────────────────────────────────────────
/** Nombre del evento con el que el panel de Progreso pide al chat que muestre y abra un paso (por step_id). */
export const stepDomId = (stepId) => `agstep-${String(stepId ?? '').replace(/[^A-Za-z0-9_-]/g, '_')}`

/** Mensaje que se envía al agente al pulsar «Reintentar» en un paso fallido. Solo con lo que ya se ve en pantalla. */
export function retryPrompt(s, t, root = '') {
  const what = chatLabel(s, t, root)
  const err = String(s?.error || clip(s?.result, 200).text || '').trim()
  return t('ux.steps.retry_msg').replace('{step}', what).replace('{error}', err)
}

const KW = {
  js: 'const let var function return if else for while do switch case break continue new class extends import from export default async await try catch finally throw typeof instanceof null undefined true false this of in',
  py: 'def return if elif else for while in not and or is None True False class import from as with try except finally raise lambda yield async await pass break continue global nonlocal',
  sh: 'if then else fi for do done while case esac function in export local return echo cd sudo',
  css: 'important',
  json: 'true false null',
}
const ALIAS = { jsx: 'js', ts: 'js', tsx: 'js', mjs: 'js', cjs: 'js', javascript: 'js', python: 'py', bash: 'sh', zsh: 'sh', shell: 'sh', html: 'html', htm: 'html', svg: 'html', xml: 'html', scss: 'css' }
/**
 * Resaltado de sintaxis mínimo, sin dependencias y sin HTML: devuelve trozos {k, v} (k = '', 'kw', 'str', 'num', 'com',
 * 'tag', 'add', 'del') que el componente pinta como <span>. Lo bastante bueno para leer un paso; no es un analizador.
 * Para textos enormes (> 20 000 caracteres) devuelve el texto tal cual, para no bloquear la interfaz.
 */
export function highlight(code, lang = '', kind = 'code') {
  const src = String(code ?? '')
  if (kind === 'diff') return src.split('\n').flatMap((l, i) => [...(i ? [{ k: '', v: '\n' }] : []),
    { k: /^(\+(?!\+\+)|\+ )/.test(l) ? 'add' : (/^(-(?!--)|- )/.test(l) ? 'del' : (l.startsWith('@@') ? 'com' : '')), v: l }])
  if (src.length > 20000) return [{ k: '', v: src }]
  const L = ALIAS[String(lang).toLowerCase()] || String(lang).toLowerCase()
  if (L === 'html') {
    const out = []; const re = /(<!--[\s\S]*?-->)|(<\/?[A-Za-z][^>]*>)/g; let i = 0, m
    while ((m = re.exec(src))) { if (m.index > i) out.push({ k: '', v: src.slice(i, m.index) }); out.push({ k: m[1] ? 'com' : 'tag', v: m[0] }); i = re.lastIndex }
    if (i < src.length) out.push({ k: '', v: src.slice(i) })
    return out
  }
  const kws = new Set((KW[L] || '').split(' ').filter(Boolean))
  if (!kws.size && L !== 'css') return [{ k: '', v: src }]
  const com = L === 'py' || L === 'sh' ? '#[^\\n]*' : '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/'
  const re = new RegExp(`(${com})|("(?:[^"\\\\\\n]|\\\\.)*"|'(?:[^'\\\\\\n]|\\\\.)*'|\`(?:[^\`\\\\]|\\\\.)*\`)|(\\b\\d+(?:\\.\\d+)?\\b)|([A-Za-z_$][\\w$]*)`, 'g')
  const out = []; let i = 0, m
  const push = (k, v) => { const last = out[out.length - 1]; if (last && last.k === k && k === '') last.v += v; else out.push({ k, v }) }
  while ((m = re.exec(src))) {
    if (m.index > i) push('', src.slice(i, m.index))
    if (m[1]) push('com', m[1]); else if (m[2]) push('str', m[2]); else if (m[3]) push('num', m[3])
    else push(kws.has(m[4]) ? 'kw' : '', m[4])
    i = re.lastIndex
  }
  if (i < src.length) push('', src.slice(i))
  return out
}

// Merge retries across intervening actions, then fold successes by operation.
// A waiting approval or active step always keeps an independent target.
export function notificationGroups(steps) {
  const groups=[], byKey=new Map()
  for (const step of steps||[]) {
    const k=stepKey(step)
    const closed=OK.has(step.status)||BAD.has(step.status)
    const prev=closed && k && byKey.get(k)
    if(prev) prev.items.push(step)
    else {
      const row={key:k,id:'g-'+step.id,items:[step]}
      groups.push(row)
      if(closed && k) byKey.set(k,row)
      else if(step.kind==='marker') byKey.clear()
    }
  }
  const done=new Map(),out=[]
  for(const g of groups){
    const a=aggregate(g.items), s=g.items[0]
    const key=OK.has(a.status)&&!a.incident && s.kind!=='marker' && (s.tool||s.label_key||s.name||'done')
    if(key && done.has(key)){
      const row=done.get(key)
      row.items.push(...g.items)
      row.summary=true
    } else {
      if(key)done.set(key,g)
      if(s.kind==='marker')done.clear()
      out.push(g)
    }
  }
  return out.map(g=>({...g,...aggregate(g.items),count:g.items.reduce((n,x)=>n+vecesDe(x),0)}))
}
