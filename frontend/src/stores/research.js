/** research.js (almacén) — la investigación abierta. Vive fuera del panel: cerrarlo no la para, y al acabar se avisa. */
import { createSignal } from 'solid-js'
import { follow } from '../services/research.js'

const KEY = 'andromeda_research_id'
const [researchOpen, setResearchOpen] = createSignal(false)
const [run, setRun] = createSignal(null)
export { researchOpen, run }
export const openResearch = () => setResearchOpen(true)
export const closeResearch = () => setResearchOpen(false)

let ctrl = null
const keep = (id) => { try { id ? localStorage.setItem(KEY, id) : localStorage.removeItem(KEY) } catch { /* modo privado */ } }
export const lastRun = () => { try { return localStorage.getItem(KEY) || '' } catch { return '' } }

/** Muestra una investigación y la sigue hasta que acabe. `onDone(vista)` solo si estaba en marcha. */
export async function watch(id, onDone) {
  ctrl?.abort()
  const mine = ctrl = new AbortController()
  if (run()?.id !== id) setRun(null)
  keep(id)
  let live = false
  const end = await follow(id, (v) => { if (ctrl === mine) { live ||= v.status === 'running'; setRun(v) } }, { signal: mine.signal })
  if (ctrl !== mine) return
  ctrl = null
  if (!end) { setRun(null); keep('') } else if (live) onDone?.(end)
}
export function leave() { ctrl?.abort(); ctrl = null; setRun(null); keep('') }
