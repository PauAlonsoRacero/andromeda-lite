import IncognitoIntro from './IncognitoIntro.jsx'
import CodeActivity from './CodeActivity.jsx'
/**
 * CodeStart.jsx — Estado vacío de Andromeda Code (sustituye al héroe del chat), como Claude Code: un único bloque centrado.
 * Sin carpeta: «Elegir entorno» + «Elegir carpeta» y las carpetas recientes (sin temporales; nombre + ruta con «~» y elipsis central).
 * Con carpeta: solo la marca; la carpeta y los permisos ya se ven (y se cambian) en la fila del compositor.
 */
import { For, Show, createSignal } from 'solid-js'
import { folders, browseAndAddFolder, removeFolder } from '../stores/codeFolders.js'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { errorMessage } from '../services/errors.js'
import { t } from '../stores/i18n.js'
import Icon from './Icon'
import { middleEllipsis } from '../services/stepgroups.js'   // UX-001: ruta con elipsis central
import { recentFolders, tildePath, folderState } from '../services/codeLayout.js'

export const FolderGlyph = (p) => (
  <svg width={p.size || 28} height={p.size || 28} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h3.6a2 2 0 0 1 1.5.7L11.3 7H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
)

export default function CodeStart(props) {
  const [err, setErr] = createSignal('')
  const folder = () => folders().find(f => f.id === codeCfg().folderId)
  // UI-A: una carpeta que ya no existe (o temporal de autopruebas que quedó registrada) nunca es «donde se trabaja»
  const state = () => folderState(folder())
  const recientes = () => recentFolders(folders().filter(f => f.id !== codeCfg().folderId), 5)
  async function forget() { setErr(''); try { await removeFolder(codeCfg().folderId) } catch (e) { setErr(errorMessage(e)) } }
  async function browse() { setErr(''); try { await browseAndAddFolder() } catch (e) { setErr(errorMessage(e)) } }
  return (
    <div class="code-start" data-testid={state() === 'ready' ? 'code-start-ready' : undefined}>
      <img class="welcome-logo chat-img-width-2" src="/andromeda-logo.png" alt="" />
      <h1 class="code-question welcome-title chat-h1-font-size-3">Andromeda Code</h1>
      <Show when={state() !== 'ready'}>
        <div class="code-start-card" data-testid="code-start">
          <Show when={state() === 'gone'}>
            <div class="code-start-gone" role="alert" data-testid="code-start-gone">
              <Icon name="warning" size={16} />
              <div><b>{t('code2.folder_gone')}</b><span title={folder().path}>{middleEllipsis(tildePath(folder().path), 48)}</span></div>
              <button class="btn btn-sm btn-ghost" onClick={forget}>{t('code.remove')}</button>
            </div>
          </Show>

          <p>{t('code.start_sub')}</p>
          <button class="code-start-row" onClick={browse} data-testid="code-start-choose">
            <Icon name="folder" size={15} /><span>{t('code.start_choose')}</span>
          </button>
          <Show when={err()}><div class="code-err" role="alert">{err()}</div></Show>
          <Show when={recientes().length}>
            <div class="code-start-cap">{t('code.start_recent')}</div>
            <ul class="code-start-list">
              <For each={recientes()}>{(f) => (
                <li><button onClick={() => setCodeCfg({ folderId: f.id })} title={f.path}>
                  <Icon name="folder" size={14} /><span class="n">{f.name}</span><Show when={f.exists === false}><Icon name="warning" size={12} /></Show>
                  <span class="p">{middleEllipsis(tildePath(f.path), 40)}</span>
                </button></li>
              )}</For>
            </ul>
          </Show>
          <Show when={props.needsModel}><button class="code-start-link" onClick={() => props.onOpenModels?.()}>{t('ui2.go_models')}</button></Show>
        </div>
      </Show>
      <Show when={!props.privateMode} fallback={<IncognitoIntro on noteOnly />}><CodeActivity /></Show>
    </div>
  )
}
