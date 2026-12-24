// Índices por id para evitar recorrer todos los proyectos por cada chat.
export const lastTouch = c => Date.parse(c.updatedAt || c.createdAt) || 0
export const newest = list => list.map(c => ({ c, time: lastTouch(c) }))
  .sort((a, b) => b.time - a.time).map(row => row.c)

export function groupHistory(conversations = [], projects = [], opts = {}) {
  const members = new Map()
  const perProject = new Map(projects.map(p => [p.id, []]))
  for (const p of projects) for (const id of p.conversationIds || []) if (!members.has(id)) members.set(id, p.id)
  const pinned = [], recent = [], sections = new Map()
  for (const c of newest(conversations)) {
    if (c.favorite) pinned.push(c)
    const pid = perProject.has(c.projectId) ? c.projectId : members.get(c.id)
    if (pid) perProject.get(pid).push(c)
    const section = typeof c.section === 'string' && c.section.trim()
    if (section) {
      if (!sections.has(section)) sections.set(section, [])
      sections.get(section).push(c)
    } else if (!pid && !c.favorite) recent.push(c)
  }
  return {
    pinned, sections: Array.from(sections, ([name, chats]) => ({ name, chats })),
    projects: projects.map(p => ({ project: p, chats: perProject.get(p.id) })),
    recent: recent.slice(0, opts.recentLimit ?? 12), recentTotal: recent.length,
  }
}

export function codeThreads(list, folders, active) {
  const byId = new Map(folders.map(f => [f.id, f]))
  const groups = new Map()
  const sorted = newest(list)
  for (const c of sorted) {
    const id = c.code?.folderId || ''
    if (!groups.has(id)) groups.set(id, { id, folder: byId.get(id), chats: [], running: 0 })
    const group = groups.get(id)
    group.chats.push(c)
    if (active.has(c.id)) group.running++
  }
  return [...groups.values()].sort((a,b) => Number(!!b.running) - Number(!!a.running))
}

export function cycleThread(ids, id, backwards) {
  if (!ids.length) return null
  const i = ids.indexOf(id)
  return ids[i < 0 ? (backwards ? ids.length - 1 : 0) : (i + (backwards ? -1 : 1) + ids.length) % ids.length]
}
