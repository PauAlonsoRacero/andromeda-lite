/**
 * place.js — De qué carpeta son los archivos de la conversación abierta: la de Andromeda Code ({folder}), la del proyecto ({project})
 * o la de trabajo ({}). Sin esto, «Abrir» buscaba la ruta en la carpeta de trabajo: 404, u otro archivo con el mismo nombre.
 */
import { createMemo, createRoot } from 'solid-js'
import { activeConvId, conversations } from './chat.js'

// Memo con igualdad propia: la lista de conversaciones cambia a menudo y no debe volver a montar las tarjetas ni recargar portadas.
export const convPlace = createRoot(() => createMemo(() => {
  const c = conversations().find(x => x.id === activeConvId())
  if (c?.code?.folderId) return { folder: c.code.folderId }
  return c?.projectId ? { project: c.projectId } : {}
}, {}, { equals: (a, b) => a.folder === b.folder && a.project === b.project }))
