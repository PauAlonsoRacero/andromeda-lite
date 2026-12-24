// folderBusy.js — ACC-03 (D5): la carpeta ya tiene una tarea que escribe. El servidor responde 409 `err.folder_busy` con el titular
// (sin texto de la tarea si es incógnito o de otra ventana) y dos salidas: esperar a que se libere o trabajar en un worktree nuevo
// (reutiliza POST /api/code/folders/{fid}/worktrees). Lógica pura e inyectable para probarla sin navegador.

/** {holder, folder} si la respuesta es «carpeta ocupada»; si no, null. */
export function parseBusy(status, body) {
  if (status !== 409 || !body || body.error_key !== 'err.folder_busy') return null
  const h = body.holder && typeof body.holder === 'object' ? body.holder : {}
  return {
    folder: typeof body.folder === 'string' ? body.folder : '',
    holder: { jobId: String(h.job_id || ''), title: typeof h.title === 'string' ? h.title.slice(0, 120) : '',
              origin: ['job', 'thread', 'schedule'].includes(h.origin) ? h.origin : 'job', sameApp: h.same_app !== false },
    canWorktree: Array.isArray(body.options) && body.options.includes('worktree') && !!body.folder,
  }
}

/** Texto del aviso: «En uso por <tarea>» si se sabe; si no, según de dónde venga el titular. `tp` = traductor pmn. */
export function busyText(busy, tp) {
  const h = busy?.holder || {}
  if (!h.sameApp) return tp('pmn.fb_other_window')
  if (h.title) return tp('pmn.fb_in_use_by').replace('{task}', h.title)
  return tp(h.origin === 'thread' ? 'pmn.fb_in_use_thread' : h.origin === 'schedule' ? 'pmn.fb_in_use_schedule' : 'pmn.fb_in_use')
}

/** Nombre válido para el worktree nuevo (mismas reglas que validWorktreeName: letras, números, «-», máx. 40). */
export function worktreeName(now = Date.now()) {
  return `tarea-${now.toString(36)}`.slice(0, 40)
}

/** Espera a que la carpeta quede libre. `get(url)` devuelve el JSON; `sleep(ms)` espera. true = libre; false = se agotó o se canceló. */
export async function waitFree(folder, { get, sleep, stepMs = 2000, maxMs = 30 * 60 * 1000, cancelled = () => false }) {
  for (let t = 0; t <= maxMs; t += stepMs) {
    if (cancelled()) return false
    try {
      const r = await get(`/api/code/folders/${encodeURIComponent(folder)}/lease`)
      if (r && r.busy === false) return true
    } catch { /* un fallo puntual no cambia nada: se sigue esperando */ }
    await sleep(stepMs)
  }
  return false
}

/** Detiene la tarea que ocupa la carpeta (solo si es de esta ventana) y espera a que la suelte. `post(url)` devuelve el JSON. */
export async function stopHolder(busy, { post, get, sleep }) {
  await post(`/api/agent/jobs/${encodeURIComponent(busy.holder.jobId)}/cancel`)
  return waitFree(busy.folder, { get, sleep, stepMs: 300, maxMs: 15000 })
}

/** Crea el worktree nuevo junto a la carpeta y devuelve el id de carpeta registrada. `post(url, body)` devuelve el JSON. */
export async function openWorktree(folder, post, now = Date.now()) {
  const f = await post(`/api/code/folders/${encodeURIComponent(folder)}/worktrees`, { name: worktreeName(now) })
  if (!f || typeof f.id !== 'string') throw new Error('worktree')
  return f.id
}
