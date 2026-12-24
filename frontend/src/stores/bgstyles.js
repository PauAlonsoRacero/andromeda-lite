// Catálogo de fondos de 1.2 («Andromeda Field», ronda UI2 del 16-dic). Los fondos anteriores (bandas, focos, olas, aurora,
// malla, ondas, nebulosa, lava, croma, estrellas) se retiraron: sus ids pasan al estilo nuevo más parecido.
// El dibujo vive en services/field.js (un solo shader); aquí solo el catálogo que usan ajustes y App.
import { DEFAULT_FIELD, FIELD_IDS, normalizeField } from '../services/field.js'

export const ALL_STYLES = FIELD_IDS
export const DEFAULT_STYLE = DEFAULT_FIELD
export const isKnownStyle = (id) => ALL_STYLES.includes(id)
export const normalizeStyle = normalizeField

/** ¿Se pinta el lienzo WebGL2? Sin WebGL2, con el contexto perdido o forzado a 'css' queda el degradado estático. */
export function shouldUseField({ webgl2, forced, lost }) {
  if (forced === 'css') return false
  if (lost) return false
  return !!webgl2
}
