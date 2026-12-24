// pluginstyles.js (store) — lista de estilos de plugins, aprobados o pendientes. Aprobar = preparar + aprobar en el servidor (ECO-07).
import { createSignal } from 'solid-js'
import axios from 'axios'
import { approvedIds } from '../services/pluginstyles.js'

export const [pluginStyles, setPluginStyles] = createSignal([])
export const [pluginStylesLimit, setPluginStylesLimit] = createSignal(20)
export const [pluginStylesLoaded, setPluginStylesLoaded] = createSignal(false)
/** Set de ids aprobados, o null si la lista aún no se cargó. */
export const approvedPluginStyleIds = () => (pluginStylesLoaded() ? approvedIds(pluginStyles()) : null)

export async function loadPluginStyles() {
  try {
    const { data } = await axios.get('/api/plugins/styles')
    setPluginStyles(Array.isArray(data?.styles) ? data.styles : [])
    setPluginStylesLimit(data?.max_approved || 20)
    setPluginStylesLoaded(true)
  } catch { /* sin plugins o sin servidor: no hay estilos que ofrecer */ }
}

/** Aprueba (`on`) o retira la aprobación de un estilo. Devuelve '' si salió bien o el mensaje del servidor. */
export async function setStyleApproval(style, on) {
  const base = `/api/plugins/${encodeURIComponent(style.plugin)}/compat`
  try {
    if (on) await axios.post(`${base}/stage`)
    await axios.post(`${base}/${on ? 'approve' : 'revoke'}`, { kind: 'style', name: style.id })
    await loadPluginStyles()
    return ''
  } catch (e) {
    return e?.response?.data?.detail || 'error'
  }
}
