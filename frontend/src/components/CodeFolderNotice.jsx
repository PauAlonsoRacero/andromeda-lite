/**
 * CodeFolderNotice.jsx — UI-B: aviso de los paneles de Code que necesitan la carpeta de la sesión (terminal, archivos, segundo plano)
 * cuando no hay carpeta o la registrada ya no existe (borrada, disco desmontado, temporal de autopruebas). En vez de fallar con
 * «la carpeta no existe»: estado vacío centrado con «Elegir carpeta…», carpetas recientes válidas y «Quitar» la que ya no está.
 * Nunca cambia la carpeta en silencio (el agente trabajaría donde no se eligió). Mismo criterio que CodeStart (codeLayout.folderState).
 */
import { For, Show, createSignal } from 'solid-js'
import { folders, browseAndAddFolder, removeFolder, missingFolder } from '../stores/codeFolders.js'
import { setCodeCfg } from '../stores/agent.js'
import { errorMessage } from '../services/errors.js'
import { recentFolders, tildePath } from '../services/codeLayout.js'
import { middleEllipsis } from '../services/stepgroups.js'
import { t } from '../stores/i18n.js'
import Icon from './Icon.jsx'

export default function CodeFolderNotice() {
  const [err, setErr] = createSignal('')
  const gone = () => missingFolder()
  const recientes = () => recentFolders(folders().filter(f => f.exists !== false), 3)
  const run = async (fn) => { setErr(''); try { await fn() } catch (e) { setErr(errorMessage(e)) } }
  return (
    <div class="env-empty" classList={{ warn: !!gone() }} role={gone() ? 'alert' : 'status'} data-testid="folder-notice">
      <Icon name={gone() ? 'warning' : 'folder'} size={22} />
      <b>{gone() ? t(gone().exists === false ? 'code2.folder_gone' : 'desk.temp') : t('code.pick_first')}</b>
      <Show when={gone()}><span class="env-sub" title={gone().path}>{middleEllipsis(tildePath(gone().path), 44)}</span></Show>
      <div class="env-acts">
        <button class="btn btn-glass" onClick={() => run(browseAndAddFolder)}><Icon name="folder" size={13} />{t('code.start_choose')}</button>
        <Show when={gone()}><button class="btn btn-ghost" onClick={() => run(() => removeFolder(gone().id))}>{t('code.remove')}</button></Show>
      </div>
      <Show when={recientes().length}>
        <ul class="env-list">
          <For each={recientes()}>{(f) => (
            <li><button onClick={() => setCodeCfg({ folderId: f.id })} title={f.path}><Icon name="folder" size={13} /><span>{f.name}</span>
              <span class="env-sub">{middleEllipsis(tildePath(f.path), 30)}</span></button></li>
          )}</For>
        </ul>
      </Show>
      <Show when={err()}><div class="env-err" role="alert">{err()}</div></Show>
    </div>
  )
}
