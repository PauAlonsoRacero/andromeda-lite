// Carpetas registradas de Code: una sola lista compartida por la barra de Code, el panel de revisión y el diálogo de conversión.
import { createSignal } from 'solid-js'
import axios from 'axios'
import { codeCfg, setCodeCfg } from './agent.js'
import { pickFolder } from '../widgets/codeMode.js'
import { folderState } from '../services/codeLayout.js'

export const [folders, setFolders] = createSignal([])

// UI-B: la carpeta de la sesión puede estar registrada y NO existir (borrada, disco desmontado, temporal limpiada). Nunca se
// cambia en silencio por otra (el agente trabajaría donde no se eligió): los paneles enseñan el aviso y piden elegir.
const current = () => folders().find(f => f.id === codeCfg().folderId) || null
export const folderStatus = () => folderState(current())          // none | gone | ready (services/codeLayout.js, compartido con UI-A)
export const activeFolder = () => (folderStatus() === 'ready' ? current() : null)
export const missingFolder = () => (folderStatus() === 'gone' ? current() : null)
export const usableFolderId = () => activeFolder()?.id || ''

export async function loadFolders() {
  const f = ((await axios.get('/api/code/folders')).data.folders || []).filter(x => !x.thread)   // la carpeta aislada de un hilo se ve en su hilo
  setFolders(f)
  if (codeCfg().folderId && !f.some(x => x.id === codeCfg().folderId)) setCodeCfg({ folderId: '' })
  return f
}
export async function addFolder(path) {
  const f = (await axios.post('/api/code/folders', { path })).data
  await loadFolders()
  setCodeCfg({ folderId: f.id })
  return f
}
export async function removeFolder(id) {
  await axios.delete(`/api/code/folders/${id}`)
  if (codeCfg().folderId === id) setCodeCfg({ folderId: '' })
  await loadFolders()
}

/** Abre el selector de carpetas del sistema y registra la elegida (devuelve null si se cancela; lanza con el mensaje si falla). */
export async function browseAndAddFolder() {
  const r = await pickFolder(window, async (u) => (await axios.post(u)).data)
  if (r.error) throw new Error(r.error)
  return r.path ? addFolder(r.path) : null
}
