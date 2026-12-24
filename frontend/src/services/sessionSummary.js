// sessionSummary.js — funciones puras del panel lateral (sin dependencias, probadas con node --test).

/** Texto «Paso X de N» del botón de la barra: null si no hay plan. */
export function stepLabel(progress, template) {
  if (!progress || !progress.total) return null
  const n = progress.current || Math.min(progress.done + 1, progress.total)
  return template.replace('{n}', String(n)).replace('{m}', String(progress.total))
}

/** Archivos creados o modificados por la IA en la conversación (bloques andromeda:write…), sin repetir ruta; gana el último. */
export function outputsFromMessages(messages) {
  const byPath = new Map()
  for (const m of messages || []) {
    for (const a of m.metadata?.file_actions || []) {
      if (!a || a.ok === false || !a.path) continue
      if (!['write', 'append', 'edit', 'create', 'mkdir'].includes(String(a.action || 'write'))) continue
      if (a.action === 'mkdir') continue
      const name = a.path.split('/').pop()
      const prev = byPath.get(a.path)
      byPath.set(a.path, { path: a.path, name, ext: (name.includes('.') ? name.split('.').pop() : '').toLowerCase(), op: a.action || 'write', version: (prev?.version || 0) + 1 })
    }
  }
  return [...byPath.values()]
}

/** Filas de «Usado en esta sesión» a partir de los mensajes de la conversación. */
export function usedFromMessages(messages, projectName = null) {
  const out = []
  let files = 0, images = 0, docs = new Set(), mem = 0, web = 0
  let firstUpload = ''
  const skills = new Set(), projects = new Set(), urls = new Map()
  const tools = {}
  const uniqueTools = new Set()
  for (const m of messages || []) {
    const up = [...(m.attachments?.files || []), ...(m.attachments?.images || [])]
    if (!firstUpload) firstUpload = up[0]?.name || ''
    files += m.attachments?.files?.length || 0
    images += m.attachments?.images?.length || 0
    for (const d of m.metadata?.rag_sources || []) docs.add(d)
    mem += Number(m.metadata?.memories_used) || 0
    // El perfil de memoria va SIEMPRE en el prompt si tiene datos: no es una «consulta» y no se muestra como tal.
    const ws = m.metadata?.web_sources
    if (Array.isArray(ws) && ws.length) { for (const w of ws) if (w?.url) urls.set(w.url, w.title || w.url) }
    else if (m.metadata?.web_search || m.metadata?.web_used) web += 1
    if (m.metadata?.skill_used) skills.add(m.metadata.skill_used)
    if (m.metadata?.project_used) projects.add(m.metadata.project_used)
    for (const st of m.metadata?.agent_steps || []) if (st.kind && st.kind !== 'plan') {
      if (['files','write','exec','chats'].includes(st.kind)) uniqueTools.add(st.name || st.kind)
      tools[st.kind] = (tools[st.kind] || 0) + 1
    }
  }
  if (files + images) out.push({ kind: 'uploads', count: files + images, first: firstUpload })
  const nDocs = docs.size + (tools.docs || 0), nMem = mem + (tools.memory || 0), nWeb = (urls.size || web) + (tools.web || 0)
  const nTools = uniqueTools.size
  for (const p of projects) out.push({ kind: 'project', name: (typeof projectName === 'function' ? projectName(p) : '') || '' })
  if (nDocs) out.push({ kind: 'docs', count: nDocs, first: [...docs][0] || '' })
  if (nMem) out.push({ kind: 'memory', count: nMem })
  if (nWeb) out.push({ kind: 'web', count: nWeb, ...(urls.size ? { first: [...urls.values()][0], sources: [...urls].map(([url, title]) => ({ url, title })) } : {}) })
  if (nTools) out.push({ kind: 'tools', count: nTools })
  for (const s of skills) out.push({ kind: 'skill', name: s })
  return out
}


/** PMN-016 «Al retomar»: secciones no vacías del resumen del backend (core/resume_brief). Solo agrupa; no infiere estados. */
export function resumeSections(brief) {
  if (!brief) return []
  const secs = [
    ['blockers', brief.blockers], ['changes', brief.changes], ['artifacts', brief.artifacts], ['decisions', brief.decisions],
  ]
  return secs.filter(([, items]) => Array.isArray(items) && items.length).map(([key, items]) => ({ key, items }))
}

/** El resumen está obsoleto si algún run tiene un seq distinto del visto (o hay un run nuevo). */
export function resumeIsStale(brief, currentMarks) {
  const seen = brief?.marks || {}
  const cur = currentMarks || {}
  return Object.keys(seen).some(k => Number(cur[k] || 0) !== Number(seen[k])) || Object.keys(cur).some(k => !(k in seen))
}
