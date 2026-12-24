import { createSignal } from 'solid-js'
import axios from 'axios'
import { attentionCount, sortThreads } from '../services/threads.js'
import { openCodePane } from './codePane.js'

export const [threadRows, setRows] = createSignal([])
export const threadsAttention = () => attentionCount(threadRows())
export const [threadError, setError] = createSignal(false)
export const [selectedThread, selectThread] = createSignal(null)
/** Hilo que hay que abrir con su «Revisión» desplegada. */
export const [reviewWanted, setReviewWanted] = createSignal(null)
export const [threadBoard, setThreadBoard] = createSignal(false)
export function revealThread(id) {
  selectThread(id)
  openCodePane('threads')
}

/** «Nuevo hilo» desde el resumen: abre el panel con el formulario listo. */
export const [creatingThread, setCreatingThread] = createSignal(false)
export function startThread() { selectThread(null); setCreatingThread(true); openCodePane('threads') }

// Una fuente por carpeta, compartida entre la conversación, el panel y la cabecera.
let reload = null
export const refreshThreads = () => reload?.()
export function watchThreads(folder) {
  setRows([]); setError(false); selectThread(null)
  if (!folder) return
  const controller = new AbortController()
  let timer, pending, again = false
  const poll = () => {
    clearTimeout(timer)
    if (controller.signal.aborted || document.hidden) return
    if (pending) { again = true; return pending }
    pending = axios.get('/api/code/threads', {
      params: { folder, resolved: 1 }, signal: controller.signal, timeout: 12000
    }).then(({ data }) => {
      if (controller.signal.aborted) return
      setError(false)
      const rows = sortThreads(data.threads)
      setRows(prev => {
        const old = new Map(prev.map(t => [t.id,t]))
        return rows.map(t => JSON.stringify(old.get(t.id)) === JSON.stringify(t) ? old.get(t.id) : t)
      })
    }).catch(() => { if (!controller.signal.aborted) setError(true) }).finally(() => {
      pending = null
      if (controller.signal.aborted) return
      const active = threadRows().some(t => !t.resolved && ['working','queued'].includes(t.state))
      timer = setTimeout(poll, again ? 0 : active ? 1800 : 7000)
      again = false
    })
    return pending
  }
  reload = poll
  document.addEventListener('visibilitychange', poll)
  poll()
  return () => {
    controller.abort(); clearTimeout(timer); reload = null
    document.removeEventListener('visibilitychange', poll)
    setRows([]); selectThread(null)
  }
}
