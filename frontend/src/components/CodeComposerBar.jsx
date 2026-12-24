/**
 * CodeComposerBar.jsx — Fila discreta bajo el compositor de Code, como Claude Code: carpeta ▾ y entorno ▾ a la izquierda, permisos ▾
 * y modelo ▾ a la derecha, en una sola línea. La rama se ve en el panel Git y el perfil de herramientas va dentro de permisos.
 */
import { createMemo, createSignal, For, onMount, Show } from 'solid-js'
import axios from 'axios'
import Dropdown from './Dropdown.jsx'
import EnvironmentPicker from './EnvironmentPicker.jsx'
import Icon from './Icon.jsx'
import { PERMISSION_MODES, pickFolder } from '../widgets/codeMode.js'
import { labelKey, descKey, writesAllowed } from '../services/permmode.js'
import { folders, loadFolders, addFolder, removeFolder } from '../stores/codeFolders.js'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { errorMessage } from '../services/errors.js'
import { t } from '../stores/i18n.js'

export default function CodeComposerBar(props) {
  const [profiles, setProfiles] = createSignal([])
  const [draft, setDraft] = createSignal('')
  const [err, setErr] = createSignal('')
  onMount(async () => {
    loadFolders().catch(() => {})
    try { setProfiles(Object.keys((await axios.get('/api/code/presets')).data.profiles || {})) } catch { /* sin perfiles */ }
  })
  const folder = () => folders().find(f => f.id === codeCfg().folderId)
  const folderOpts = createMemo(() => folders().map(f => ({ id: f.id, label: f.name, hint: f.exists === false ? t('code.missing') : '' })))
  const permOpts = createMemo(() => PERMISSION_MODES.map(m => ({ id: m, label: t(labelKey(m)), hint: t(descKey(m)) })))
  const profileOpts = () => ['', ...profiles()]
  const permTitle = () => [t(descKey(codeCfg().permission)), codeCfg().profile && `${t('code.profile')}: ${codeCfg().profile}`].filter(Boolean).join(' · ')
  async function add(path, close) {
    setErr('')
    try { await addFolder(path); setDraft(''); close?.() } catch (e) { setErr(errorMessage(e)) }
  }
  async function browse(close) {
    setErr('')
    const r = await pickFolder(window, async (u) => (await axios.post(u)).data)
    if (r.error) { setErr(r.error); return }
    if (r.path) add(r.path, close)
  }
  async function forget(close) {
    const id = codeCfg().folderId
    if (!id) return
    try { await removeFolder(id); close?.() } catch (e) { setErr(errorMessage(e)) }
  }
  return (
    <>
      <div class="code-cbar" role="toolbar" aria-label={t('code.selector')} data-testid="code-composer-bar">
        <Dropdown icon={<Icon name="folder" size={13} />} value={codeCfg().folderId} options={folderOpts()} ariaLabel={t('code.folder')}
          placeholder={t('code2.folder_ph')} width="auto" plain up onPick={(id) => setCodeCfg({ folderId: id })}
          footer={(close) => (
            <>
              <button onClick={() => browse(close)}>{t('code.browse')}</button>
              <div class="code-addrow">
                <input type="text" placeholder={t('code.path_ph')} aria-label={t('code.path_ph')} value={draft()} onInput={(e) => setDraft(e.currentTarget.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && draft().trim()) add(draft().trim(), close); e.stopPropagation() }} />
                <button disabled={!draft().trim()} onClick={() => add(draft().trim(), close)}>{t('code.add')}</button>
              </div>
              <Show when={folder()}><button class="danger" onClick={() => forget(close)}>{t('code.remove')}</button></Show>
              <Show when={err()}><div class="code-err" role="alert">{err()}</div></Show>
            </>
          )} />
        <EnvironmentPicker compact value={codeCfg().env || 'local'} onChange={(env) => setCodeCfg({ env })} />
        <span class="code-cbar-gap" />
        <Dropdown icon={codeCfg().profile ? <Icon name="bolt" size={13} /> : undefined} value={codeCfg().permission || PERMISSION_MODES[0]} options={permOpts()}
          ariaLabel={t('code.permission')} title={permTitle()} width="auto" plain up align="right" onPick={(id) => setCodeCfg({ permission: id })}
          footer={profiles().length ? (close) => (
            <div role="group" aria-label={t('code.profile')} class="code-cbar-tools">
              <small>{t('code.profile')}</small>
              <For each={profileOpts()}>{(p) => (
                <button aria-pressed={(codeCfg().profile || '') === p} onClick={() => { setCodeCfg({ profile: p }); close() }}>
                  <span>{p || t('ux.code.tools_all')}</span><Show when={(codeCfg().profile || '') === p}><Icon name="check" size={13} /></Show>
                </button>
              )}</For>
            </div>
          ) : undefined} />
        <button data-power-btn class="code-cbar-model" onClick={props.onPower} title={t('code2.model')} aria-label={`${t('code2.model')}: ${props.model || t('disp.auto')}`} data-testid="code-model">
          <span>{props.model || t('disp.auto')}</span><Show when={props.level}><i>{t('cs.lvl_' + props.level)}</i></Show><Icon name="chevronDown" size={13} />
        </button>
        <span class="sr-only" role="status" aria-live="polite" data-testid="perm-live">{t('code.perm_now')} {t(labelKey(codeCfg().permission))}</span>
      </div>
      <Show when={!writesAllowed(codeCfg().permission)}><div class="perm-plan-note" role="note" data-testid="perm-plan-note">{t('code.perm_plan_banner')}</div></Show>
    </>
  )
}
