/**
 * folderAccess.js — UI7-ACC (19-dic). «Analiza la app que tengo en /Users/…» respondía «no tengo permiso» y no había forma de darlo.
 * Ahora: se detecta la ruta local del mensaje, se ofrece «Dar acceso» (carpeta registrada como en Code, permiso «preguntar»: leer sí,
 * cambiar siempre con aprobación) y la conversación queda conectada a esa carpeta; los mensajes siguientes van al agente con ella.
 * Puro salvo `grant`, que recibe el `post` inyectado (probado con node --test).
 */
const KEY = 'andromeda_conv_folders'

// Rutas absolutas de macOS/Linux (/Users/…, /home/…, ~/…) y de Windows (C:\…). Se excluyen URLs y rutas de la API.
const RE = /(?:^|[\s"'«(])((?:~|\/(?:Users|home|Volumes|mnt|opt|srv|var\/www|private|tmp|Applications))(?:\/[^\s"'»)<>|]+)+|[A-Za-z]:\\(?:[^\s"'»)<>|\\]+\\?)+)/g

export function detectLocalPaths(text) {
  const out = []
  for (const m of String(text || '').matchAll(RE)) {
    const p = m[1].replace(/[.,;:!?]+$/, '')
    if (p.length > 3 && !out.includes(p)) out.push(p)
  }
  return out.slice(0, 3)
}

const norm = (p) => String(p || '').replace(/\\/g, '/').replace(/\/+$/, '')
/** ¿La ruta está dentro de alguna carpeta ya conectada? */
export function covered(path, folders) {
  const p = norm(path)
  return (folders || []).some(f => { const r = norm(f.path); return r && (p === r || p.startsWith(r + '/')) })
}

/** Carpeta a conceder: si la ruta parece un archivo (tiene extensión), su carpeta. */
export function folderOf(path) {
  const p = String(path || '').replace(/[\\/]+$/, '')
  const last = p.split(/[\\/]/).pop() || ''
  return /\.[A-Za-z][A-Za-z0-9]{0,5}$/.test(last) && !last.startsWith('.') ? p.slice(0, p.length - last.length - 1) || p : p
}

export const baseName = (p) => String(p || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || String(p || '')

function load(storage) { try { return JSON.parse(storage?.getItem(KEY) || '{}') || {} } catch { return {} } }

/** Carpeta conectada a una conversación (o null). */
export function attachedFor(conv, storage = globalThis.localStorage) {
  const v = load(storage)[conv || 'nueva']
  return v && v.id && v.path ? v : null
}

export function attach(conv, folder, { storage = globalThis.localStorage, incognito = false } = {}) {
  if (incognito || !storage) return folder                     // incógnito: no se guarda nada, solo vale para este envío
  const all = load(storage)
  all[conv || 'nueva'] = { id: folder.id, path: folder.path, name: folder.name || baseName(folder.path) }
  try { storage.setItem(KEY, JSON.stringify(all)) } catch { /* sin almacenamiento */ }
  return all[conv || 'nueva']
}

export function detach(conv, storage = globalThis.localStorage) {
  const all = load(storage); delete all[conv || 'nueva']
  try { storage.setItem(KEY, JSON.stringify(all)) } catch { /* sin almacenamiento */ }
}

/** Registra la carpeta en el servidor (misma ruta que el modo Code). Devuelve {ok, folder} o {ok:false, error}. */
export async function grant(path, post) {
  const target = folderOf(path)
  try {
    const d = await post('/api/code/folders', { path: target })
    const f = d.folder || d
    return { ok: true, folder: { id: f.id, path: f.path || target, name: f.name || baseName(f.path || target) } }
  } catch (e) {
    const msg = e?.response?.data?.detail || e?.message || String(e)
    return { ok: false, error: msg }
  }
}

/** Opciones del trabajo del agente para una conversación con carpeta conectada: leer sin preguntar, cambiar con aprobación. */
export const jobOptions = (folder) => (folder ? { folder_id: folder.id, permission_mode: 'ask', mode: 'act' } : {})
