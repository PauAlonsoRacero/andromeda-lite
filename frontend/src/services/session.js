/**
 * session.js — Token de sesión de la API local (F21 / F43).
 *
 * El backend inyecta el token en el index.html (<meta name="andromeda-token">)
 * y exige la cabecera X-Andromeda-Token en todo método con efectos. Una web
 * ajena no puede leer ese meta (mismo origen), así que no puede escribir ni
 * borrar archivos aunque conozca el puerto.
 *
 * Este módulo debe importarse ANTES que cualquier otro que haga peticiones
 * (index.jsx lo importa el primero): envuelve window.fetch y fija la cabecera
 * por defecto de axios, que es lo que usan los ~35 componentes.
 */
import axios from 'axios'
import { envolverFetch, interceptorAxios } from './localorigin.js'

function readToken() {
  try {
    const meta = document.querySelector('meta[name="andromeda-token"]')
    if (meta && meta.content) return meta.content
  } catch { /* sin DOM */ }
  // Solo en desarrollo (Vite sirve su propio index.html sin token): el backend
  // lo entrega por /api/session si ANDROMEDA_ENVIRONMENT=development.
  if (import.meta.env && import.meta.env.DEV) {
    try {
      const x = new XMLHttpRequest()
      x.open('GET', '/api/session', false)
      x.send()
      if (x.status === 200) return JSON.parse(x.responseText).token || ''
    } catch { /* backend de desarrollo no disponible */ }
  }
  return ''
}

export const sessionToken = readToken()

if (sessionToken) {
  // N41-001: el token ya NO es una cabecera por defecto de axios (viajaría a cualquier URL absoluta): un interceptor lo añade solo
  // si el destino final es el origen local, también en las instancias de `axios.create` (que no heredan interceptores).
  const origin = window.location.origin
  const add = interceptorAxios(sessionToken, origin)
  axios.interceptors.request.use(add)
  const _create = axios.create.bind(axios)
  axios.create = (cfg) => { const inst = _create(cfg); inst.interceptors.request.use(add); return inst }

  window.fetch = envolverFetch(window.fetch.bind(window), sessionToken, origin)
}
