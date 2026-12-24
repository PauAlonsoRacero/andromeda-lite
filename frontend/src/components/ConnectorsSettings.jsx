import { createUniqueId } from 'solid-js'
import RepoScout from './RepoScout.jsx'
/** Ajustes → Conectores: sub-apartados «MCP» (servidores MCP) y «CLI» (herramientas de línea de comandos en sandbox). */
import { createSignal, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import MCPPanel from './MCPPanel.jsx'
import CliPanel from './CliPanel.jsx'

export default function ConnectorsSettings() {
  const group = createUniqueId()
  const [sub, setSub] = createSignal('mcp')
  const items = [{ id: 'mcp', label: 'MCP' }, { id: 'cli', label: 'CLI' }]
  const idx = () => items.findIndex(x => x.id === sub())
  return (
    <div class="conn-settings">
      <div class="conn-head">
        <h2 class="conn-title">{t('settings.mcp')}</h2>
        <div class="mac-seg conn-seg" role="tablist" aria-label={t('settings.mcp')} style={`--n:${items.length};--i:${idx()}`}>
          <span class="mac-seg-thumb" aria-hidden="true" />
          {items.map(it => <button role="tab" id={group + '-' + it.id} aria-controls={group} tabindex={sub() === it.id ? 0 : -1} aria-selected={sub() === it.id} class={sub() === it.id ? 'on' : ''} onClick={() => setSub(it.id)}>{it.label}</button>)}
        </div>
      </div>
      <RepoScout/>
      <div id={group} role="tabpanel" aria-labelledby={group + '-' + sub()} tabindex="0">
      <Show when={sub() === 'mcp'}><MCPPanel /></Show>
      <Show when={sub() === 'cli'}><CliPanel /></Show>
      </div>
    </div>
  )
}
