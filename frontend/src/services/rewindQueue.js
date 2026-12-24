/** rewindQueue.js — cliente de la cola de rehacer persistente (CODE-07). Nunca lanza: si el servidor no responde, la interfaz sigue con lo que tiene en memoria. */
import axios from 'axios'

const url = (conv) => `/api/code/rewind-queue/${encodeURIComponent(conv)}`

/** Guarda la cola; devuelve {persisted, reason} o null si falló. En incógnito el servidor solo la guarda en memoria. */
export async function saveRedoQueue(conv, body) {
  try {
    const r = await axios.put(url(conv), body, { validateStatus: () => true })
    return r.status === 200 ? r.data : null
  } catch { return null }
}
export async function loadRedoQueue(conv) {
  try {
    const r = await axios.get(url(conv), { validateStatus: () => true })
    return r.status === 200 ? (r.data?.queue || null) : null
  } catch { return null }
}
export async function dropRedoQueue(conv) {
  try { await axios.delete(url(conv), { validateStatus: () => true }) } catch { /* sin servidor no hay nada que borrar */ }
}
