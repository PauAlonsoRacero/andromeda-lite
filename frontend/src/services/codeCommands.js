// codeCommands.js — comandos «/» propios de Andromeda Code. Cada uno abre o usa algo que ya existía (paneles, compactar, pregunta lateral…);
// ninguno concede permisos. Puro: la red y la interfaz llegan en `d` (node --test).

/** nombre → admite argumentos. La descripción es `pmn.cs_<nombre>`. */
export const CODE_COMMANDS = { plan: false, btw: true, context: false, compact: true, diff: false, rewind: false, init: false, permissions: false,
  agents: false, tasks: false, doctor: false }
const PANE = { diff: 'changes', rewind: 'changes', tasks: 'tasks' }

/** Lista para el menú: los de Code primero, los de la carpeta después y los generales que no choquen. */
export function codeCatalog(general, project, tp) {
  const code = Object.keys(CODE_COMMANDS).map(name => ({ name, description: tp('pmn.cs_' + name), kind: 'action', aliases: [], source: 'code' }))
  const taken = new Set([...code.map(c => c.name), ...(general || []).map(c => c.name)])
  const own = (project || []).filter(c => !taken.has(c.name)).map(c => ({ ...c, kind: 'project', aliases: [], source: 'project' }))
  return [...code, ...own, ...(general || []).filter(c => !(c.name in CODE_COMMANDS))]
}

/** «/btw algo» → {name, args}; null si no es un comando de Code o de la carpeta. */
export function codeSlashOf(text, project = []) {
  const m = /^\s*\/([a-z0-9][\w-]*)(?:\s+([\s\S]*))?$/i.exec(text || '')
  if (!m) return null
  const name = m[1].toLowerCase(), args = (m[2] || '').trim()
  if (name in CODE_COMMANDS) return args && !CODE_COMMANDS[name] ? null : { name, args }
  const own = project.find(c => c.name === name)
  return own ? { name, args, own } : null
}

/** Texto de un comando de la carpeta con sus argumentos. Va al compositor como borrador: lo escribe el repositorio, lo envía la persona. */
export function projectDraft(cmd, args = '') {
  return cmd.text.includes('$ARGUMENTS') ? cmd.text.replaceAll('$ARGUMENTS', () => args) : cmd.text + (args ? `\n\n${args}` : '')
}

/** Uso de la ventana en la última respuesta medida: {used, total, pct} o null. */
export function contextUse(data) {
  const r = (data?.recent || [])[0]
  const total = r?.num_ctx || data?.num_ctx?.num_ctx || 0
  const used = (r?.prompt_eval_count || 0) + (r?.eval_count || 0)
  return total && used ? { used, total, pct: Math.min(100, Math.round((used / total) * 100)) } : null
}

/** Ejecuta un comando. Devuelve el texto que se enseña en el chat ('' si no hay nada que decir). */
export async function runCodeCommand({ name, args, own }, d) {
  const { tp } = d
  if (own) { d.draft(projectDraft(own, args)); return '' }
  if (PANE[name]) { d.openPane(PANE[name]); return '' }
  if (name === 'plan') { const on = d.permission() !== 'plan'; d.setPermission(on ? 'plan' : 'ask'); return tp(on ? 'pmn.cs_plan_on' : 'pmn.cs_plan_off') }
  if (name === 'permissions') return d.permissionText()
  if (name === 'init') { d.send(tp('pmn.cs_init_prompt')); return '' }
  if (name === 'btw') {
    if (!args) return tp('pmn.cs_btw_need')
    if (!d.jobId()) return tp('pmn.cs_btw_idle')
    d.note(`${args}\n\n…`)
    return `${args}\n\n${(await d.post(`/api/agent/jobs/${encodeURIComponent(d.jobId())}/aside`, { question: args.slice(0, 2000) })).answer || ''}`
  }
  if (name === 'agents') {
    const r = await d.get(`/api/cc/subagents${d.folderId() ? `?folder_id=${encodeURIComponent(d.folderId())}` : ''}`)
    return [...(r.builtin || []), ...(r.profiles || [])].map(p => `${p.name}: ${p.description || ''}`).join('\n')
  }
  if (name === 'context') {
    const u = contextUse(await d.get(`/api/agent/context${d.model() ? `?model=${encodeURIComponent(d.model())}` : ''}`))
    return u ? `${tp('pmn.cs_ctx_used')}: ${u.used.toLocaleString()} / ${u.total.toLocaleString()} (${u.pct} %)` : tp('pmn.cs_ctx_none')
  }
  if (name === 'compact') {
    const messages = d.history()
    if (messages.length < 6) return tp('pmn.cs_compact_short')
    if (!d.model()) return tp('pmn.sl_model_need')
    d.note(tp('pmn.cs_compact_run'))
    const r = await d.post('/api/agent/compact', { messages, model: d.model(), conv_id: d.conv(), instructions: args, incognito: d.incognito() })
    if (r.info?.compacted === false || !r.messages?.length) return tp('pmn.cs_compact_short')
    d.saveCompact(r.messages)
    return tp('pmn.cs_compact_done')
  }
  return doctor(d)
}

/** /doctor: comprueba lo que hace falta para trabajar. Solo lee. */
async function doctor(d) {
  const { tp } = d, ask = (u) => d.get(u).catch(() => null)
  const id = d.folderId(), f = id && encodeURIComponent(id)
  const [git, lease, box, hooks] = await Promise.all([id ? ask(`/api/code/folders/${f}/git`) : null, id ? ask(`/api/code/folders/${f}/lease`) : null,
    ask('/api/agent/sandbox'), ask('/api/agent/hooks')])
  const line = (ok, key, extra = '') => `${ok ? '✓' : '✗'} ${tp('pmn.cs_doc_' + key)}${extra ? ': ' + extra : ''}`
  return [line(!!d.model(), 'model', d.model()), line(!!id && !!lease, 'folder', d.folderName()), line(!!git && git.git !== false && git.is_repo !== false, 'git', git?.branch || ''),
    line(!!lease && !lease.busy, 'free', lease?.holder?.title || ''), line(!!box && box.available !== false, 'sandbox', box?.kind || box?.name || ''),
    line(!!hooks && !hooks.error, 'hooks', hooks?.error || '')].join('\n')
}
