// designsystem.js — ART2-016: precedencia petición > sistema > defecto (espejo del backend `design_system.resolve`) y ayudas de vista.
export const DEFAULT_TOKENS = { '--primary': '#3b5bdb', '--background': '#ffffff', '--text': '#1f2937' }
const TOKEN_K = /^--[a-z0-9-]{1,40}$/
const TOKEN_V = /^[#a-zA-Z0-9 ,.()%/"'_-]{1,80}$/

export function resolveTokens(request, system, defaults = DEFAULT_TOKENS) {
  return { ...defaults, ...((system && system.tokens) || {}), ...(request || {}) }
}

/** Solo lo que el backend aceptaría (la validación real es la del servidor). */
export const tokenValido = (k, v) => TOKEN_K.test(String(k)) && TOKEN_V.test(String(v)) && !/url\(|@import|expression|javascript:/i.test(String(v))

/** Cuerpo de POST /api/art2/design-system/{pid}/apply. */
export const applyRequest = (artifacts, tokens) => ({ artifacts: (artifacts || []).slice(0, 20), tokens: tokens || {} })
