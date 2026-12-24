// P62: los proyectos viven en el backend (fuente canónica); localStorage queda como caché para la interfaz.
// · Al arrancar: importación explícita e idempotente de lo que hubiera en el navegador; el backend informa conflictos.
// · Al guardar: cada proyecto cambiado se envía con la revisión que se vio; si otra ventana lo cambió antes (409) NO se
//   sobrescribe: se adopta la versión del backend y se avisa. Nada de «gana el último» en silencio.
const KEY = 'andromeda_projects'
const MIGRATED = 'andromeda_projects_migrated'

const leer = () => { try { return JSON.parse(localStorage.getItem(KEY) || '[]') } catch { return [] } }
const escribir = (l) => { try { localStorage.setItem(KEY, JSON.stringify(l)) } catch { /* sin almacenamiento */ } }

async function req(method, url, body) {
  const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
  let data = null
  try { data = await r.json() } catch { /* sin cuerpo */ }
  return { status: r.status, data }
}

/** Importa la caché del navegador y devuelve la lista canónica (o la local si el backend no responde). */
export async function syncOnStart() {
  const local = leer()
  const snapshot = JSON.stringify(local)
  try {
    let conflicts = []
    if (local.length) {
      const r = await req('POST', '/api/projects/import', { projects: local })
      if (r.status !== 200) return { list: local, conflicts: [] }
      conflicts = r.data.conflicts || []
      if (r.data.verified) { try { localStorage.setItem(MIGRATED, new Date().toISOString()) } catch { /* ignorar */ } }
    }
    const { status, data } = await req('GET', '/api/projects')
    if (status !== 200) return { list: local, conflicts }
    // Lo que el backend no conoce (inválido según sus cuotas) se conserva en local para no perderlo.
    const ids = new Set(data.projects.map(p => p.id))
    const lista = [...data.projects, ...local.filter(p => !ids.has(p.id))]
    // Una edición local durante el GET prevalece hasta que termine su propio guardado.
    if (JSON.stringify(leer()) !== snapshot) return { list: leer(), conflicts }
    escribir(lista)
    return { list: lista, conflicts }
  } catch { return { list: local, conflicts: [] } }
}

const CAMPOS = ['name', 'description', 'instructions', 'mode', 'schedule', 'conversationIds', 'preferences']

/** Envía al backend los proyectos que cambiaron entre `prev` y `next`. Devuelve la lista final y los conflictos. */
export async function pushChanges(prev, next) {
  const antes = new Map(prev.map(p => [p.id, p]))
  const despues = new Map(next.map(p => [p.id, p]))
  const conflictos = []
  let lista = next
  for (const p of next) {
    const a = antes.get(p.id)
    try {
      if (!a) {
        const r = await req('POST', '/api/projects', p)
        if (r.status === 200) lista = lista.map(x => x.id === p.id ? { ...x, revision: r.data.revision } : x)
        continue
      }
      const cambios = {}
      for (const k of CAMPOS) if (JSON.stringify(a[k]) !== JSON.stringify(p[k])) cambios[k] = p[k]
      if (!Object.keys(cambios).length) continue
      const r = await req('PUT', `/api/projects/${encodeURIComponent(p.id)}`, { changes: cambios, revision: a.revision || 1 })
      if (r.status === 200) lista = lista.map(x => x.id === p.id ? { ...x, revision: r.data.revision } : x)
      else if (r.status === 409) { conflictos.push(p.id); lista = lista.map(x => x.id === p.id ? r.data.current : x) }
    } catch { /* sin backend: queda en local y se importa en el próximo arranque */ }
  }
  for (const id of antes.keys()) {
    if (!despues.has(id)) { try { await req('DELETE', `/api/projects/${encodeURIComponent(id)}`) } catch { /* ignorar */ } }
  }
  escribir(lista)
  return { list: lista, conflicts: conflictos }
}

let cola = Promise.resolve()
/**
 * Vincula (`on`) o desvincula una conversación de un proyecto, en local YA y en el backend a continuación (UI-05).
 * Antes el vínculo solo se escribía en localStorage: al volver a Proyectos, la importación lo veía como un cambio ajeno,
 * avisaba de «conflicto» y adoptaba la versión del servidor, que no lo tenía → la conversación desaparecía de «Recientes».
 * Las llamadas se encadenan (cada una ve la revisión que dejó la anterior); si otra ventana cambió el proyecto (409) se adopta su
 * versión y se reaplica SOLO este vínculo, sin pisar lo suyo.
 */
export function setProjectLink(projectId, convId, on) {
  const edit = (ids) => (on ? [convId, ...ids.filter(x => x !== convId)] : ids.filter(x => x !== convId))
  escribir(leer().map(p => (p.id === projectId ? { ...p, conversationIds: edit(p.conversationIds || []) } : p)))
  cola = cola.then(async () => {
    try {
      for (let intento = 0; intento < 2; intento++) {
        const p = leer().find(x => x.id === projectId)
        if (!p) return
        const r = await req('PUT', `/api/projects/${encodeURIComponent(projectId)}`, { changes: { conversationIds: p.conversationIds || [] }, revision: p.revision || 1 })
        if (r.status === 200) { escribir(leer().map(x => (x.id === projectId ? { ...x, revision: r.data.revision } : x))); return }
        if (r.status !== 409 || !r.data?.current) return
        escribir(leer().map(x => (x.id === projectId ? { ...r.data.current, conversationIds: edit(r.data.current.conversationIds || []) } : x)))
      }
    } catch { /* sin backend: queda en local y se importa en el próximo arranque */ }
  })
  return cola
}
