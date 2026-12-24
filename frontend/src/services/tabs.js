// Navegación por teclado de un grupo de pestañas (patrón WAI-ARIA «tabs» con activación automática).
// Función pura: dado el orden de los ids, el activo y la tecla, devuelve el id al que ir (o null si la tecla no es de navegación).
export function nextTab(ids, current, key, rtl = false) {
  if (!Array.isArray(ids) || !ids.length) return null
  const i = Math.max(0, ids.indexOf(current))
  const fwd = rtl ? 'ArrowLeft' : 'ArrowRight'
  const back = rtl ? 'ArrowRight' : 'ArrowLeft'
  if (key === fwd) return ids[(i + 1) % ids.length]
  if (key === back) return ids[(i - 1 + ids.length) % ids.length]
  if (key === 'Home') return ids[0]
  if (key === 'End') return ids[ids.length - 1]
  return null
}
