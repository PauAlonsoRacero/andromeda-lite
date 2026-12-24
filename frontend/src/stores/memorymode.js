// PMN-006: política de memoria elegida por la persona (normal | history_no_memory | read_only | temporary). Se envía como `memory_mode`
// en chat y agente; el SERVIDOR la resuelve (desconocida → falla cerrado) e incógnito siempre manda. No concede herramientas ni archivos.
import { createSignal } from 'solid-js'

export const MEMORY_MODES = ['normal', 'history_no_memory', 'read_only', 'temporary']
const KEY = 'andromeda_memory_mode'
const read = () => { try { const v = localStorage.getItem(KEY); return MEMORY_MODES.includes(v) ? v : 'normal' } catch { return 'normal' } }
const [mode, setModeSig] = createSignal(read())
export const memoryMode = mode
export function setMemoryMode(v) {
  const m = MEMORY_MODES.includes(v) ? v : 'normal'
  setModeSig(m)
  try { localStorage.setItem(KEY, m) } catch { /* sin almacenamiento: vale para esta sesión */ }
}
/** Campo para el cuerpo de la petición: solo si se aparta del modo normal (así no cambia lo que se envía por defecto). */
export const memoryModeField = () => (mode() === 'normal' ? {} : { memory_mode: mode() })
