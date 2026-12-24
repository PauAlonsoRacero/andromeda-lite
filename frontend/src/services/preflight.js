// preflight.js — 16-dic: ¿le vendría bien a la tarea un plugin, conector o skill que no está activo? Se pregunta ANTES de ejecutarla.
// Antes la propuesta llegaba al TERMINAR (Pau: «eso me lo tendría que haber dicho antes»). Ahora: se consulta al backend (local, sin
// modelo), y si hay propuesta se muestra y se espera a la decisión (activar / ahora no / nunca) con un tope; luego empieza la tarea.
// Funciones puras con dependencias inyectadas (probadas con node --test).
import { normalize } from './installSuggest.js'

export const PREFLIGHT_WAIT_MS = 60000

/**
 * @param {object} o
 * @param {string} o.text  lo que pidió el usuario
 * @param {(url:string, body:object)=>Promise<object|null>} o.post
 * @param {(card:object)=>void} o.show  muestra la tarjeta; recibe { s, conv, incognito, preflight: true, onDone }
 * @returns {Promise<{asked: boolean, choice: 'none'|'accept'|'later'|'never'|'timeout'|'error', id?: string}>}
 */
export async function preflightSuggest({ text, conv = 'chat', incognito = false, post, show, waitMs = PREFLIGHT_WAIT_MS, timer = setTimeout }) {
  if (!String(text || '').trim()) return { asked: false, choice: 'none' }
  let data
  try { data = await post('/api/capabilities/install-suggest', { text: String(text).slice(0, 4000), conv, incognito }) } catch { data = null }
  if (!data) return { asked: false, choice: 'error' }
  const s = normalize(data.suggestion)
  if (!s) return { asked: true, choice: 'none' }
  if (s.kind === 'skill') return { asked: false, choice: 'none' }      // una skill se usa con «/nombre»: no hace falta parar la tarea
  return new Promise((resolve) => {
    let done = false
    const finish = (choice) => { if (done) return; done = true; resolve({ asked: true, choice, id: s.id }) }
    show({ s, conv, incognito, preflight: true, onDone: finish })
    timer(() => finish('timeout'), waitMs)
  })
}
