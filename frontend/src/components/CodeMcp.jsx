import { toast } from './Toaster.jsx'
/** CodeMcp.jsx — Servidores MCP de ESTA carpeta (se guardan en tu equipo, no en el repositorio) y interruptor para usarlos en el agente. */
import { Show, createSignal, createEffect } from 'solid-js'
import axios from 'axios'
import { codeCfg, setCodeCfg } from '../stores/agent.js'
import { parseMcpText } from '../widgets/codeMode.js'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

const EXAMPLE = '{\n  "servers": {\n    "ejemplo": {\n      "command": ["npx", "-y", "paquete-mcp"],\n      "env": {},\n      "read_only_tools": []\n    }\n  }\n}'

export default function CodeMcp() {
  const [text, setText] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const fid = () => codeCfg().folderId
  createEffect(async () => {
    setMsg('')
    if (!fid()) { setText(''); return }
    try {
      const c = (await axios.get(`/api/code/folders/${fid()}/mcp`)).data
      setText(Object.keys(c.servers || {}).length ? JSON.stringify(c, null, 2) : '')
    } catch (e) { setMsg(errorMessage(e)) }
  })
  async function save() {
    const p = parseMcpText(text())
    if (!p.ok) { setMsg(p.error); return }
    try {
      const c = (await axios.put(`/api/code/folders/${fid()}/mcp`, p.cfg)).data
      setText(Object.keys(c.servers).length ? JSON.stringify(c, null, 2) : ''); setMsg(''); toast.success(t('code.mcp_saved'))
      if (!Object.keys(c.servers).length) setCodeCfg({ projectMcp: false })
    } catch (e) { setMsg(errorMessage(e)) }
  }
  return (
    <div class="code-tab">
      <Show when={fid()} fallback={<div class="sheet-note">{t('code.no_folder')}</div>}>
        <div class="sheet-note">{t('code.mcp_note')}</div>
        <textarea rows="9" spellcheck="false" placeholder={EXAMPLE} value={text()} onInput={(e) => setText(e.currentTarget.value)} aria-label={t('code.tab_mcp')} />
        <div class="code-add">
          <button class="btn btn-glass" onClick={save}>{t('code.mcp_save')}</button>
        </div>
        <label class="code-check"><input type="checkbox" checked={codeCfg().projectMcp} onChange={(e) => setCodeCfg({ projectMcp: e.currentTarget.checked })} /> {t('code.mcp_use')}</label>
        <div class="sheet-note">{t('code.mcp_warn')}</div>
      </Show>
      <Show when={msg()}><div class="sheet-note" role="status">{msg()}</div></Show>
    </div>
  )
}
