import { envPrivate } from '../../stores/artifactCreate.js'
import { createSignal } from 'solid-js'
import { createCoChat, createRunGuard, pickModel } from './cochat.js'
import { requestChange, reduceRun, resultLines, exportOnly, IDLE } from './generate.js'
import { fetchArt, emitRevision } from './artcollab.js'
import { viewing } from './selstate.js'
import { ta } from './art2Text.js'
import { t } from '../../stores/i18n.js'
import { forcedModel } from '../../stores/activeModel.js'

const guard = createRunGuard()
const threads = new Map()
export const envRun = id => thread(id).run()
export const envMessages = id => thread(id).messages()
export const cancelFromEnv = id => thread(id).co.cancel()
export const envBusy = id => thread(id).busy()

/** Modelos de chat disponibles según el registro de Andromeda (no se pregunta a un motor concreto). */
async function chatModels() {
  const response = await fetch('/api/models/active')
  if (!response.ok) throw new Error(t('err.no_model_available') + ' · HTTP ' + response.status)
  const data = await response.json()
  return (data.models || []).map(x => x?.name ?? x).filter(n => typeof n === 'string' && !/embed|bge|nomic|minilm|e5-|rerank/i.test(n))
}

/** El artefacto aún se llama como su tipo («Documento»): la primera petición puede ponerle título. */
export const untitled = a => !a.title || a.title === t(`studio.type_${a.type}`)

function thread(id) {
  if (threads.has(id)) return threads.get(id)
  const [messages, setMessages] = createSignal([])
  const [busy, setBusy] = createSignal(false)
  const [run, setRun] = createSignal(IDLE)
  let abort = null
  const add = m => setMessages(old => [...old.slice(-79), m])
  const update = (req, patch) => setMessages(old => old.map(m => m.req === req ? { ...m, ...patch } : m))
  const co = createCoChat({
    guard, fetchFull: fetchArt, setBusy,
    getModel: () => pickModel({ list: chatModels, forced: forcedModel, onFallback: (was) => add({ role: 'assistant', note: true, content: ta('art2.model_fallback', { was, now: ta('gen.auto') }) }) }), convId: () => 'artifact:' + id,
    template: '{ask}',
    addUserMessage: content => add({ role: 'user', content }),
    startAssistantMessage: req => add({ role: 'assistant', req, streaming: true }),
    appendToken: (content, _a, _b, req) => update(req, { content }),
    finalizeMessage: (req, meta) => update(req, { ...meta, streaming: false }),
    failMessage: (req, error) => update(req, { error, content: error === 'no_model' ? ta('art2.no_model') : String(error), streaming: false }),
    // Sin modelo elegido a mano decide el servidor: el que está en uso y siempre local; uno remoto no se elige solo.
    // La petición se hace sobre el artefacto abierto; no pasa por el agente general, que podía contestar sin tocar nada.
    runAgent: async ({ editorText, model, artifact, selection, snippet, files, extra }) => {
      if (exportOnly(editorText)) return { status: 'done', text: ta('gen.export'), result: { type: 'done', exports: true } }
      abort = new AbortController()
      setRun({ ...IDLE, status: 'running', phase: 'starting' })
      try {
        const last = await requestChange(id, {
          ask: editorText, model: model === forcedModel() ? model : undefined, rename: untitled(artifact), target: selection || undefined, selection: snippet || undefined, view: viewing() ?? undefined, files: files || [],
          history: messages().filter(m => m.role === 'user').slice(0, -1).slice(-4).map(m => m.content), incognito: envPrivate() || undefined, ...extra,
        }, { signal: abort.signal, onEvent: ev => setRun(s => reduceRun(s, ev)) })
        const lines = resultLines(last, ta)
        if (last.type === 'error') return { status: 'error', error: lines.join('\n') }
        return { status: 'done', text: last.changed ? lines.join('\n\n') : last.text, result: last }
      } catch (e) {
        if (abort?.signal.aborted) return { status: 'cancelled', text: ta('gen.cancelled') }
        throw e
      } finally { abort = null; setRun(IDLE) }
    },
    cancelAgent: () => abort?.abort(),
    history: () => [],
    onArt: (art, actor) => { if (art?.id === id) emitRevision(art, actor) },
  })
  threads.set(id, { messages, co, busy, run })
  return threads.get(id)
}

export const sendFromEnv = (a, text, opts) => thread(a.id).co.send(a, text, opts)
