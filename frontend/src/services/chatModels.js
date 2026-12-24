// Modelos de Ollama con los que se puede conversar (los de embeddings no sirven). null si no se pudo leer la lista.
import { createSignal } from 'solid-js'

// Modelos cuyas conversaciones Ollama puede dejar en el disco (solo importa en incógnito)
export const [diskTrace, setDiskTrace] = createSignal([])

const EMBED = /embed|bge|nomic|minilm|e5-|rerank/i

export async function fetchChatModels(get = fetch) {
  try {
    const d = await (await get('/api/models/ollama')).json()
    setDiskTrace(d.disk_trace || [])
    return (d.models || []).filter(m => !EMBED.test(String(m?.name ?? m)))
  } catch { return null }
}
