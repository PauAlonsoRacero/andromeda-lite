/**
 * sidepanel.js — Panel lateral derecho «Progreso / Salidas / Usado en esta sesión».
 *
 * Se abre con el botón de archivo de la barra superior. Progreso y Salidas
 * vienen del backend (`/api/agent/session`: plan vigente y archivos cambiados
 * por punto de control). «Usado» se deriva de la conversación activa: cargas,
 * documentos del proyecto, memoria y búsqueda web que de verdad se usaron.
 */
import { createSignal, createMemo } from 'solid-js'
import { chatState, activeConvId } from './chat.js'
import { usedFromMessages, outputsFromMessages } from '../services/sessionSummary.js'
import { agentRun } from './agent.js'
import { planProgress } from '../services/agentRun.js'

export { stepLabel } from '../services/sessionSummary.js'

export const [sidePanelOpen, setSidePanelOpen] = createSignal(false)
export const [session, setSession] = createSignal({ plan: [], outputs: [], progress: { done: 0, total: 0, current: null } })

const PIN_KEY = 'andromeda_sp_pinned'
const readPin = () => { try { return localStorage.getItem(PIN_KEY) === '1' } catch { return false } }
/** Fijado: el panel se acopla a la derecha como columna y el chat se estrecha (en vez de flotar encima). */
export const [sidePanelPinned, setSidePanelPinned] = createSignal(readPin())
export const togglePin = () => { const v = !sidePanelPinned(); setSidePanelPinned(v); try { localStorage.setItem(PIN_KEY, v ? '1' : '0') } catch { /* sin almacenamiento */ } return v }

export const toggleSidePanel = () => setSidePanelOpen(v => !v)
export const closeSidePanel = () => setSidePanelOpen(false)

let refreshId = 0, owner = null
export async function refreshSession(incognito = false) {
  const id = ++refreshId
  const conv = activeConvId() || chatState.conversationId || 'agent'
  if (owner !== conv || incognito) {
    owner = conv
    setSession({ plan: [], outputs: [], progress: { done: 0, total: 0, current: null } })
  }
  try {
    const r = await fetch(`/api/agent/session?conv=${encodeURIComponent(conv)}&incognito=${incognito ? 'true' : 'false'}`)
    if (!r.ok) return
    const data = await r.json()
    if (refreshId === id && conv === (activeConvId() || chatState.conversationId || 'agent')) setSession(data)
  } catch { /* sin backend: el panel conserva lo último que vio */ }
}

export const used = createMemo(() => {
  const run = agentRun()
  const msgs = run.steps.length && chatState.isStreaming ? [...chatState.messages, { metadata: { agent_steps: run.steps } }] : chatState.messages
  const nameOf = (id) => {
    try { return (JSON.parse(localStorage.getItem('andromeda_projects') || '[]').find(x => x.id === id) || {}).name || '' } catch { return '' }
  }
  return usedFromMessages(msgs, nameOf)
})

/** Plan efectivo: el del trabajo en curso (en vivo) o, si no hay, el guardado en el servidor. */
export const livePlan = createMemo(() => (agentRun().plan.length ? agentRun().plan : session().plan))
export const liveProgress = createMemo(() => (agentRun().plan.length ? planProgress(agentRun().plan) : session().progress))

/** Archivos que la IA creó o modificó en esta conversación (bloques de archivo de las respuestas). */
export const msgOutputs = createMemo(() => outputsFromMessages(chatState.messages))
