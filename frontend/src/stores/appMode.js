/**
 * appMode.js — Modo de la app: «chat» (Andromeda Chat) o «code» (Andromeda Code), como Claude y Claude Code en la misma app.
 *
 * El modo es INDEPENDIENTE de la página: abrir Proyectos, Artefactos o Personalizar desde Code no te saca de Code (antes el modo
 * se deducía de la pestaña activa y cualquier página distinta de «code» volvía al menú de Chat). Cada modo tiene sus propios
 * chats, proyectos y artefactos; los conectores son comunes y las skills/plugins pueden valer para uno o para los dos.
 * Las funciones puras se prueban sin DOM (test/appMode.test.mjs).
 */
import { createSignal } from 'solid-js'

export const MODES = ['chat', 'code']
const KEY = 'andromeda_app_mode'
const ART_KEY = 'andromeda_artifact_modes'

export const normMode = (m) => (m === 'code' ? 'code' : 'chat')
/** Página de inicio de cada modo. */
export const modeHome = (m) => (normMode(m) === 'code' ? 'code' : 'chat')
/** Proyecto → modo (los antiguos, sin campo, son de Chat). */
export const projectMode = (p) => (p && p.mode === 'code' ? 'code' : 'chat')
export const filterProjects = (list, mode) => (list || []).filter(p => projectMode(p) === normMode(mode))
/** Artefacto → modo según el registro {ruta: modo}; lo no registrado es de Chat. */
export const artifactMode = (path, map) => ((map || {})[path] === 'code' ? 'code' : 'chat')
export const filterArtifacts = (list, mode, map) => (list || []).filter(a => artifactMode(a.path, map) === normMode(mode))
/** Añade rutas al registro con el modo en que se crearon (sin mutar). */
export const tagArtifacts = (map, paths, mode) => {
  const out = { ...(map || {}) }
  for (const p of paths || []) if (p) out[p] = normMode(mode)
  return out
}

const read = () => { try { return normMode(localStorage.getItem(KEY)) } catch { return 'chat' } }
const [appMode, setRaw] = createSignal(read())
export { appMode }
export function setAppMode(m) {
  const v = normMode(m)
  setRaw(v)
  try { localStorage.setItem(KEY, v) } catch { /* solo conveniencia: sin almacenamiento se queda en memoria */ }
}

export function readArtifactModes() { try { return JSON.parse(localStorage.getItem(ART_KEY) || '{}') || {} } catch { return {} } }
export function rememberArtifacts(paths, mode = appMode()) {
  try { localStorage.setItem(ART_KEY, JSON.stringify(tagArtifacts(readArtifactModes(), paths, mode))) } catch { /* sin almacenamiento */ }
}
