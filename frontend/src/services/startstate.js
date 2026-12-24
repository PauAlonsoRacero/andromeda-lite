/**
 * startstate.js — BOOT-04: ¿se muestra Start y en qué paso empieza? Lógica pura (probada en node).
 * Claves: la nueva `start_done` ('done' | 'skipped') y la antigua `onboarding_done` (true) de versiones anteriores:
 * quien ya la tenía no vuelve a ver Start (se migra a `start_done: 'done'` sin repetirlo).
 * Pasos: 0 hola · 1 ollama · 2 modelos · 3 activación · 4 listo.
 */
export const STEPS = ['hello', 'ollama', 'models', 'activate', 'ready']

export function migrateKeys({ startDone, onboardingDone }) {
  if (startDone === 'done' || startDone === 'skipped') return { startDone, write: null }
  if (onboardingDone === true || onboardingDone === 'true') return { startDone: 'done', write: 'done' }
  return { startDone: null, write: null }
}

/** { show, step, reminder } según el estado guardado y lo que hay en el equipo. */
export function decideStart({ startDone, onboardingDone, ollama, hasModels, hasActive }) {
  const m = migrateKeys({ startDone, onboardingDone })
  if (m.startDone === 'done') return { show: false, step: null, reminder: false, write: m.write }
  if (m.startDone === 'skipped') return { show: false, step: null, reminder: !ollama || !hasModels, write: null }
  if (ollama && hasModels && hasActive) return { show: false, step: null, reminder: false, write: 'done' }   // ya está listo
  return { show: true, step: 'hello', reminder: false, write: null }
}

/** Siguiente paso tras «Hola» según lo detectado (no se enseña lo que ya está hecho). */
export function firstPendingStep({ ollama, hasModels, hasActive }) {
  if (!ollama) return 'ollama'
  if (!hasModels) return 'models'
  if (!hasActive) return 'activate'
  return 'ready'
}

/** Comando literal para instalar Ollama (SEC-02: se muestra; Andromeda no lo ejecuta). */
export function ollamaInstallCommand(os) {
  const o = String(os || '').toLowerCase()
  if (o.startsWith('darwin') || o.startsWith('mac')) return 'brew install ollama'
  if (o.startsWith('win')) return 'winget install --id Ollama.Ollama -e'
  return 'curl -fsSL https://ollama.com/install.sh | sh'
}
