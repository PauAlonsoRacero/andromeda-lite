// PMN-027: overrides de apariencia/accesibilidad de la persona. Locales al equipo (localStorage); 'system' = seguir al SO.
import { createSignal } from 'solid-js'
import { cleanThemeMode, cleanTri, cleanTextScale } from '../services/display.js'

const KEY = 'andromeda_syspref'
function load() {
  try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {} } catch { return {} }
}
const init = load()
const [state, setState] = createSignal({
  theme: cleanThemeMode(init.theme), reduceMotion: cleanTri(init.reduceMotion), contrast: cleanTri(init.contrast),
  transparency: cleanTri(init.transparency), textScale: cleanTextScale(init.textScale),
})
export const syspref = state
export function setSyspref(patch) {
  const n = { ...state(), ...patch }
  n.theme = cleanThemeMode(n.theme); n.reduceMotion = cleanTri(n.reduceMotion); n.contrast = cleanTri(n.contrast)
  n.transparency = cleanTri(n.transparency); n.textScale = cleanTextScale(n.textScale)
  setState(n)
  try { localStorage.setItem(KEY, JSON.stringify(n)) } catch { /* modo privado */ }
}
