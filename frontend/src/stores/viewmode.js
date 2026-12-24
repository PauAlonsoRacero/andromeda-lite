// UX-008: modo de vista del trabajo del agente en el chat. Normal (defecto: herramientas plegadas, respuestas completas) ·
// Thinking (más el razonamiento) · Verbose (cada paso desplegado) · Resumen (solo respuestas y cambios). Ctrl+O cambia de modo.
// El texto del asistente nunca se pliega: el modo solo afecta a los pasos.
import { createSignal } from 'solid-js'
import { VIEW_MODES, nextViewMode } from '../services/stepgroups.js'
import { isImeComposing, focusInfo } from '../services/keymap.js'

const CLAVE = 'andromeda_view_mode'
const inicial = (() => { try { const v = localStorage.getItem(CLAVE); return VIEW_MODES.includes(v) ? v : 'normal' } catch { return 'normal' } })()
const [viewMode, _set] = createSignal(inicial)
export { viewMode }
export function setViewMode(m) {
  if (!VIEW_MODES.includes(m)) return false
  _set(m)
  try { localStorage.setItem(CLAVE, m) } catch { /* sin almacenamiento */ }
  return true
}
export const cycleViewMode = () => setViewMode(nextViewMode(viewMode()))

let instalado = false
/** Atajo Ctrl+O (⌘O en macOS no: abre archivos en muchas apps; se usa Ctrl en todas las plataformas, como Claude Code). */
export function installViewModeShortcut(target = globalThis.window) {
  if (instalado || !target?.addEventListener) return
  instalado = true
  target.addEventListener('keydown', (e) => {
    if (isImeComposing(e) || e.repeat) return
    if (e.target && focusInfo(e.target).scope === 'terminal') return       // PMN-018: Ctrl+O es del terminal (readline)
    if (e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'o' || e.key === 'O')) { e.preventDefault(); cycleViewMode() }
  })
}
