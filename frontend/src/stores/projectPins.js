import { createSignal } from 'solid-js'

const key = 'andromeda.project.pins'
function read() {
  try {
    const ids = JSON.parse(localStorage.getItem(key))
    return new Set(Array.isArray(ids) ? ids : [])
  } catch { return new Set() }
}

const [pins, setPins] = createSignal(read())
export const projectPinned = id => pins().has(id)
export function toggleProjectPin(id) {
  const next = new Set(pins())
  if (next.has(id)) next.delete(id)
  else next.add(id)
  setPins(next)
  try { localStorage.setItem(key, JSON.stringify([...next])) } catch { /* solo sesión */ }
}
