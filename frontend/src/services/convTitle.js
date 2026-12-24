// convTitle.js — título automático de una conversación: su primer mensaje, entero hasta MAX_TITLE. Lo que no quepa lo recorta la barra que
// lo enseña, no el título: antes se guardaba cortado a 42 letras y con «…», así que salía a medias aunque sobrara sitio.
import { MAX_TITLE } from './titleEdit.js'

const flat = (x) => String(x ?? '').replace(/\s+/g, ' ').trim()
const legacy = (m) => String(m ?? '').slice(0, 42) + (String(m ?? '').length > 42 ? '…' : '')
const firstUser = (msgs) => (msgs || []).find(m => m?.role === 'user' && m.content)?.content

/** Primer mensaje en una línea; si es más largo, cortado entre palabras. */
export function titleFrom(message) {
  const s = flat(message)
  if (s.length <= MAX_TITLE) return s
  const cut = s.slice(0, MAX_TITLE - 1), sp = cut.lastIndexOf(' ')
  return (sp > MAX_TITLE * .6 ? cut.slice(0, sp) : cut) + '…'
}

/**
 * Título al guardar. Se mantiene el que puso el usuario (antes, el siguiente mensaje se lo pisaba); solo se rehace si seguía siendo el
 * automático, para que acompañe al primer mensaje si este cambia.
 */
export function nextTitle(conv, msgs, fallback) {
  const auto = titleFrom(firstUser(msgs)) || fallback
  const cur = conv?.title, before = firstUser(conv?.messages)
  if (!cur || (!conv.titled && (before == null || cur === legacy(before) || cur === titleFrom(before)))) return auto
  return cur
}

/** Recupera el título entero de las conversaciones guardadas con el corte antiguo. Devuelve la misma si no hay nada que arreglar. */
export function healTitle(conv) {
  const m = firstUser(conv?.messages)
  return m != null && !conv.titled && conv.title !== titleFrom(m) && conv.title === legacy(m) ? { ...conv, title: titleFrom(m) } : conv
}
