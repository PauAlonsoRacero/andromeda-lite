// qa10_fixture_1_1.mjs — QA-10: genera las PETICIONES que el frontend REAL (stores/chat.js y stores/settings.js) manda a
// /api/uistate al usar la app. No escribe datos a mano: llama a addUserMessage, startAssistantMessage, appendToken,
// finalizeMessage, failMessage, newConversation, beginEdit, archiveConversation, y a los setters de ajustes.
// Salida (stdout): JSON [{key, value}] en el orden en que el navegador habría hecho los PUT.
// Uso: node --conditions=browser scripts/qa10_fixture_1_1.mjs   (cwd = raíz del repo; necesita frontend/node_modules)
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'

const raiz = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const mem = {}
globalThis.localStorage = { getItem: k => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v) }, removeItem: k => { delete mem[k] } }
const puts = []
const convs = new Map()      // 3-dic: el frontend guarda las conversaciones una a una en /api/chats/{id} (PUT/DELETE)
globalThis.fetch = async (url, o) => {
  const m = String(url).match(/\/api\/uistate\/([^/?]+)$/)
  if (m && o && o.method === 'PUT') puts.push({ key: decodeURIComponent(m[1]), value: JSON.parse(o.body).value })
  const c = String(url).match(/\/api\/chats\/([^/?]+)$/)
  if (c && o && o.method === 'PUT') convs.set(decodeURIComponent(c[1]), JSON.parse(o.body))
  if (c && o && o.method === 'DELETE') convs.delete(decodeURIComponent(c[1]))
  return { ok: true, json: async () => ({}) }
}
const imp = f => import(pathToFileURL(path.join(raiz, 'frontend', 'src', f)).href)
const chat = await imp('stores/chat.js')
const st = await imp('stores/settings.js')

// Ajustes tal como los guarda la interfaz al cambiarlos
st.setTheme('dark'); st.setTemperature(0.4); st.setResponseStyle('conciso'); st.setAutoTitle(true)
st.setCustomInstructions('Responde siempre en español.\nUsa ejemplos breves.'); st.setNetworkEgress(false)
st.setAccent('andromeda'); st.setDesign('1.1')

let n = 0
function turno(pregunta, respuesta, meta = { model: 'qwen3:8b', tokens: respuesta.length }, adjuntos = null) {
  const id = 'req-' + (++n)
  chat.addUserMessage(pregunta, adjuntos)
  chat.startAssistantMessage(id)
  for (const t of respuesta.match(/.{1,7}/gs) || []) chat.appendToken(t)
  chat.finalizeMessage(id, meta)
}

// 1) Conversación corriente
chat.newConversation()
turno('¿Qué es un índice B-tree?', 'Un B-tree es una estructura de árbol equilibrado que mantiene los datos ordenados.')
turno('Dame un ejemplo en SQL', 'CREATE INDEX idx_usuario ON usuarios(email);\n```sql\nSELECT * FROM usuarios WHERE email = ?;\n```')
turno('Gracias', 'De nada.')

// 2) Caracteres no ASCII, saltos de línea, comillas, emoji
chat.clearMessages(); chat.newConversation()
turno('ñandú — 日本語 — emoji 🚀 — "comillas" y \\ barra\ncon salto', 'Recibido: ñandú, 日本語, 🚀.\n\nTabla:\n| a | b |\n|---|---|\n| 1 | 2 |')

// 3) Con adjuntos (imagen y archivo) y una respuesta fallida
chat.clearMessages(); chat.newConversation()
turno('Mira esta imagen', 'Veo un píxel.', { model: 'gemma3:12b' }, { images: ['data:image/png;base64,iVBORw0KGgo='], files: [{ name: 'notas.txt', size: 120 }] })
chat.addUserMessage('Y ahora otra cosa'); chat.startAssistantMessage('req-fallo'); chat.failMessage('req-fallo', 'Ollama no responde')

// 4) Editar un mensaje (ramas) y varios especialistas
chat.clearMessages(); chat.newConversation()
turno('Resume el RGPD', 'El RGPD regula la protección de datos personales en la UE.', { model: 'qwen3:8b', specialists_used: ['legal', 'redactor'] })
turno('Más corto', 'Protege datos personales en la UE.')
if (chat.beginEdit(0)) turno('Resume el RGPD en una frase', 'Protege los datos personales en la UE.')

// 5) Conversación de proyecto y una archivada
chat.clearMessages(); chat.newConversation('proyecto-1')
turno('Plan del proyecto', 'Paso 1, paso 2, paso 3.')
chat.clearMessages(); chat.newConversation()
turno('Para archivar', 'Hecho.')
const ids = chat.conversations().map(c => c.id)
chat.archiveConversation(ids[0])

// PERF-ARCH 2: el guardado de conversaciones va agrupado (250 ms); al ocultar/cerrar la ventana se vuelca. Aquí se vuelca igual.
chat.flushConversationsNow()
await new Promise(r => setTimeout(r, 400))      // el guardado incremental es asíncrono
if (convs.size) puts.push({ key: 'andromeda_conversations', value: [...convs.values()] })

// Lo que quedó en el navegador: último PUT de cada clave
const ultimo = new Map()
for (const p of puts) ultimo.set(p.key, p.value)
process.stdout.write(JSON.stringify([...ultimo].map(([key, value]) => ({ key, value })), null, 1))
