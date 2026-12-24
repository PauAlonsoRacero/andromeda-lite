// Modelos de Ollama con los que se puede conversar (los de embeddings no sirven). null si no se pudo leer la lista.
const EMBED = /embed|bge|nomic|minilm|e5-|rerank/i

export async function fetchChatModels(get = fetch) {
  try {
    const d = await (await get('/api/models/ollama')).json()
    return (d.models || []).filter(m => !EMBED.test(String(m?.name ?? m)))
  } catch { return null }
}
