/**
 * privateChat.js — 23-dic. En incógnito el chat se escribía en el historial y en chats.db como cualquier otro, aunque Ajustes promete
 * «el chat no se guarda». Ahora las conversaciones de incógnito llevan `private: true`, viven solo en la memoria de la ventana y ni la
 * caché, ni el backend, ni las listas, ni las copias las ven. Funciones puras, sin DOM.
 */
export const isPrivate = (c) => !!(c && c.private)
/** Lo único que puede guardarse, listarse o exportarse. */
export const savedOnly = (convs) => (convs || []).filter(c => !isPrivate(c))

/** Copia privada de una conversación guardada: se sigue hablando con su contexto sin escribir nada en la original. */
export function privateCopy(conv, { id, messages, title, now }) {
  const { favorite: _f, section: _s, topicKey: _t, archived: _a, archivedAt: _d, ...rest } = conv || {}
  return { title, createdAt: now, ...rest, id, private: true, messages }
}
