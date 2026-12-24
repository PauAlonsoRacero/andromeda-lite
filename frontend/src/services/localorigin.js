/** localorigin.js — ¿esta petición va al ORIGEN local? (N41-001). Decide con `URL`, no con prefijos de texto:
 *  `startsWith('/')` admitía `//externo` y `startsWith(origin)` admitía `http://127.0.0.1:8000.evil.com`. Funciones puras (sin DOM). */
const HEADER = 'X-Andromeda-Token'

function comoTexto(input) {
  if (input == null) return ''
  if (typeof input === 'string') return input
  if (typeof input.href === 'string') return input.href          // URL
  if (typeof input.url === 'string') return input.url            // Request
  return ''
}

export function esOrigenLocal(input, origin, base) {
  const raw = comoTexto(input)
  if (!raw || /^\s|\\/.test(raw)) return false                    // vacío, espacios iniciales o barras invertidas (los navegadores las tratan como «/»)
  try {
    return new URL(raw, base || origin).origin === new URL(origin).origin
  } catch { return false }
}

export function envolverFetch(fetchBase, token, origin) {
  return (input, init = {}) => {
    try {
      if (esOrigenLocal(input, origin)) {
        const h = new Headers(init.headers || (input && typeof input !== 'string' && input.headers) || undefined)
        if (!h.has(HEADER)) h.set(HEADER, token)
        init = { ...init, headers: h }
      }
    } catch { /* si falla, la petición sale sin tocar (y sin token) */ }
    return fetchBase(input, init)
  }
}

/** Interceptor de petición de axios: añade el token solo si el destino FINAL (baseURL + url) es el origen local. */
export function interceptorAxios(token, origin) {
  return (config) => {
    try {
      const base = new URL(config.baseURL || '/', origin).href
      if (esOrigenLocal(config.url || '', origin, base)) {
        if (config.headers && typeof config.headers.set === 'function') config.headers.set(HEADER, token)
        else config.headers = { ...(config.headers || {}), [HEADER]: token }
      }
    } catch { /* sin token */ }
    return config
  }
}
