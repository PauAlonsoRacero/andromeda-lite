/**
 * CodeView.jsx — Andromeda Code compuesto como Claude Code: la conversación en el centro y, a la derecha, un panel plegado por
 * defecto que abre el botón de la barra superior. Las sesiones viven en la barra lateral de la app; la carpeta, el entorno, el modelo
 * y los permisos, en la fila bajo el compositor (CodeComposerBar). Sin barra de herramientas propia ni columna de sesiones.
 */
import { createEffect, createSignal, on, onMount, onCleanup } from 'solid-js'
import { loadFolders } from '../stores/codeFolders.js'
import Chat from './Chat.jsx'
import CodePanel from './CodePanel.jsx'
import { activeConvId, conversations, setConvCode } from '../stores/chat.js'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { kindOf, normalizeCode } from '../services/convKind.js'
import { dock, closeDock } from '../stores/dock.js'
import { paneMax, paneOpen, paneVisible, resetCodePanels, toggleCodeDock } from '../stores/codePane.js'

export default function CodeView(props) {
  // La carpeta, el perfil, el entorno y los permisos son de CADA sesión de Code: al cambiar de sesión se cargan los suyos y los cambios se guardan en ella.
  onCleanup(resetCodePanels)
  let applied = null
  createEffect(() => {
    const id = activeConvId()
    const c = conversations().find(x => x.id === id)
    if (c && kindOf(c) === 'code' && applied !== id) { if(applied)resetCodePanels(); applied = id; setCodeCfg({ env: 'local', envProfile: '', ...normalizeCode(c.code || {}) }) }
  })
  createEffect(on(codeCfg, (cfg) => { const id = activeConvId(); if (id && applied === id) setConvCode(id, cfg) }, { defer: true }))
  onMount(() => loadFolders().catch(() => {}))
  // En Code los paneles van DENTRO de Code (CodePanel): el dock flotante antiguo no puede quedarse tapándolo
  onMount(() => { if (dock().open) closeDock() })
  // El atajo del dock (Ctrl/⌘+`) sigue llegando: en Code abre y cierra ESTE panel en vez de no hacer nada.
  createEffect(on(() => dock().open, (open) => { if (open) { closeDock(); toggleCodeDock() } }, { defer: true }))
  // Ancho real del área de Code: el panel derecho se limita con él (antes con la ventana, y se salía por la derecha)
  let el
  const [w, setW] = createSignal(0)
  onMount(() => {
    if (!el) return
    setW(el.clientWidth)
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => setW(el.clientWidth))
    ro.observe(el)
    onCleanup(() => ro.disconnect())
  })
  return (
    <div class="code-view studio19" classList={{ compact19: w() > 0 && w() < 805, 'pane-max': paneOpen() && paneMax() && paneVisible().length > 0 }} ref={el}>
      <div class="code-main">
        <div class="code-chat"><Chat incognito={props.incognito} onOpenModels={props.onOpenModels} codeView /></div>
      </div>
      <CodePanel compact={() => w() > 0 && w() < 805} incognito={props.incognito} containerWidth={w} />
    </div>
  )
}
