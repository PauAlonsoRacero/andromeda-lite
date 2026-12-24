// Ramas de conversación (como «‹ 2/3 ›» de ChatGPT, Claude y Gemini): al editar un mensaje del usuario, lo que venía
// después NO se pierde; queda como otra versión a la que se vuelve con las flechas.
//
// Modelo: el mensaje del usuario en el punto de edición lleva `branches = { tails, cur }`.
//   · tails[k] = mensajes desde ese punto hasta el final de la rama k (la rama actual `cur` va a null: está «viva» en el chat).
// Todo son funciones puras sobre arrays, sin estado: se prueban sin navegador.

const limpio = (m) => { if (!m || !m.branches) return m; const { branches, ...resto } = m; return resto }  

/** Prepara editar el mensaje `index`: devuelve los mensajes que se quedan y las ramas que llevará el mensaje nuevo. */
export function startBranch(messages, index) {
  const first = messages[index]
  if (!first || first.role !== 'user') return null
  const tail = messages.slice(index).map((m, i) => (i === 0 ? limpio(m) : m))
  const prior = first.branches
  const tails = prior ? prior.tails.slice() : []
  if (prior) tails[prior.cur] = tail; else tails.push(tail)
  tails.push(null)
  return { prefix: messages.slice(0, index), branches: { tails, cur: tails.length - 1 } }
}

/** Cambia a la rama `k` del mensaje `index`. Devuelve los mensajes nuevos (o los mismos si no se puede). */
export function switchBranch(messages, index, k) {
  const first = messages[index]
  const b = first && first.branches
  if (!b || !Number.isInteger(k) || k < 0 || k >= b.tails.length || k === b.cur) return messages
  const tails = b.tails.slice()
  tails[b.cur] = messages.slice(index).map((m, i) => (i === 0 ? limpio(m) : m))   // guarda la rama que se deja
  const destino = tails[k]
  if (!destino || !destino.length) return messages
  tails[k] = null
  return [...messages.slice(0, index), { ...destino[0], branches: { tails, cur: k } }, ...destino.slice(1)]
}

export const branchInfo = (m) => (m && m.branches ? { cur: m.branches.cur, total: m.branches.tails.length } : null)

// ── ART2-030: artefactos ligados a ramas ──
// Los ids de artefacto que un tramo de mensajes tocó: los de `metadata.artifacts` (lista) y los de los resultados de herramientas
// («Artefacto creado: id=…», «Parche aplicado…» llevan el id en la llamada). Solo ids con la forma exacta del backend (12 hex).
const ID_ART = /^[a-f0-9]{12}$/
export function artifactIdsIn(messages) {
  const out = new Set()
  for (const m of messages || []) {
    for (const id of (m && m.metadata && Array.isArray(m.metadata.artifacts) ? m.metadata.artifacts : [])) if (ID_ART.test(String(id))) out.add(String(id))
    const txt = typeof (m && m.content) === 'string' ? m.content : ''
    for (const x of txt.matchAll(/\bid=([a-f0-9]{12})\b/g)) out.add(x[1])
  }
  return [...out].slice(0, 20)
}

/** Cuerpo de POST /api/art2/branch al ramificar el mensaje `index` (la cola vieja = lo que se deja atrás). `null` si no hay artefactos que bifurcar. */
export function branchArtifactsRequest(conversationId, messageId, index, tail) {
  const ids = artifactIdsIn(tail)
  if (!ids.length || !conversationId) return null
  return { ids, conversation: String(conversationId), message: String(messageId || ''), index: Number(index) || 0 }
}

/** Aplica el mapa {original: copia} devuelto por el backend a los ids citados en `metadata.artifacts` de los mensajes de la rama nueva. */
export function remapArtifacts(messages, mapping) {
  const map = mapping || {}
  return (messages || []).map((m) => {
    const arts = m && m.metadata && m.metadata.artifacts
    if (!Array.isArray(arts) || !arts.some((id) => map[id])) return m
    return { ...m, metadata: { ...m.metadata, artifacts: arts.map((id) => map[id] || id) } }
  })
}
