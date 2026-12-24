// NEW-03 + NEW-05: tareas remotas de servidores MCP e interfaces de conectores, dentro del panel MCP.
// Cancelar muestra «solicitada» hasta que el servidor la confirma. Las interfaces van en un iframe sin mismo origen ni red;
// sus acciones vuelven al backend (mcpAppBridge.js) y pasan por los permisos normales.
import { createSignal, onMount, onCleanup, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { checkMessage, handle, reply } from '../services/mcpAppBridge.js'

const STATES = ['working', 'input_required', 'completed', 'failed', 'cancelled']

function AppFrame(p) {
  let frame
  const onMsg = async (ev) => {
    const c = checkMessage(ev, frame?.contentWindow)
    if (!c.ok) {
      if (c.id != null && ev.source === frame?.contentWindow) frame.contentWindow.postMessage(reply(c.id, null, { code: -32601, message: c.why }), '*')
      return
    }
    const r = await handle(c.msg, p.session, (u, b) => axios.post(u, b).then(x => x.data))
    if (c.msg.id != null) frame?.contentWindow?.postMessage(r, '*')
  }
  window.addEventListener('message', onMsg)
  onCleanup(() => {
    window.removeEventListener('message', onMsg)
    axios.delete(`/api/mcp/apps/${encodeURIComponent(p.session.id)}`).catch(() => {})
  })
  return (
    <div style="margin-top:var(--sp-2)">
      <div style="font-size:var(--fs-sm);color:var(--text-3);margin-bottom:var(--sp-1)">{t('mcp.app_note')}</div>
      <iframe ref={frame} title={p.session.tool} sandbox="allow-scripts" referrerpolicy="no-referrer"
        src={p.session.frame} style="width:100%;height:360px;border:1px solid var(--border);background:var(--bg-2)" />
      <button class="btn" onClick={p.onClose}>{t('common.close')}</button>
    </div>
  )
}

export default function McpRemote(p) {
  const [tasks, setTasks] = createSignal([])
  const [apps, setApps] = createSignal([])
  const [open, setOpen] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [res, setRes] = createSignal({})

  const load = async () => {
    try { setTasks((await axios.get('/api/mcp/tasks')).data.tasks || []) } catch { setTasks([]) }
    try { setApps((await axios.get('/api/mcp/apps')).data.tools || []) } catch { setApps([]) }
  }
  onMount(load)
  const act = async (fn) => { setMsg(''); try { await fn() } catch (e) { setMsg(errorMessage(e)) } await load() }
  const refresh = (id) => act(() => axios.post(`/api/mcp/tasks/${id}/refresh`))
  const cancel = (id) => act(() => axios.post(`/api/mcp/tasks/${id}/cancel`))
  const result = (id) => act(async () => {
    const r = (await axios.get(`/api/mcp/tasks/${id}/result`)).data.result
    setRes({ ...res(), [id]: r.text })
  })
  const openApp = (a) => act(async () => {
    const s = (await axios.post('/api/mcp/apps', { server_id: a.server_id, tool: a.tool, project_id: p.projectId || '' })).data.session
    setOpen({ ...s, project_id: p.projectId || '' })
  })
  const label = (x) => STATES.includes(x.status) ? t('mcp.ts_' + x.status) : x.status
  const cancelLabel = (x) => x.cancel === 'requested' ? t('mcp.t_cancel_req') : x.cancel === 'confirmed' ? t('mcp.t_cancel_ok') : ''

  return (
    <Show when={tasks().length > 0 || apps().length > 0}>
      <div class="mcp-remote" style="margin:var(--sp-4) 0">
        <Show when={msg()}><div class="banner banner-error">{msg()}</div></Show>
        <Show when={tasks().length > 0}>
          <div style="font-weight:var(--fw-semibold);margin-bottom:var(--sp-2)">{t('mcp.tasks')}</div>
          <For each={tasks()}>{(x) => (
            <div style="display:flex;flex-wrap:wrap;gap:var(--sp-2);align-items:center;padding:var(--sp-2) 0;border-bottom:1px solid var(--border)">
              <span><b>{x.server_id}</b> · {x.tool}</span>
              <span>{label(x)}</span>
              <Show when={cancelLabel(x)}><span>{cancelLabel(x)}</span></Show>
              <Show when={!x.reachable}><span style="color:var(--text-3)">{t('mcp.t_offline')}</span></Show>
              <button class="btn" onClick={() => refresh(x.id)}>{t('common.refresh')}</button>
              <Show when={x.status === 'completed' || x.status === 'failed'}>
                <button class="btn" onClick={() => result(x.id)}>{t('mcp.t_result')}</button>
              </Show>
              <Show when={x.status === 'working' || x.status === 'input_required'}>
                <button class="btn" disabled={x.cancel === 'requested'} onClick={() => cancel(x.id)}>{t('common.cancel')}</button>
              </Show>
              <Show when={res()[x.id] != null}><pre style="white-space:pre-wrap;width:100%;max-height:200px;overflow:auto">{res()[x.id]}</pre></Show>
            </div>
          )}</For>
        </Show>
        <Show when={apps().length > 0}>
          <div style="font-weight:var(--fw-semibold);margin:var(--sp-3) 0 var(--sp-2)">{t('mcp.apps')}</div>
          <For each={apps()}>{(a) => (
            <div style="display:flex;gap:var(--sp-2);align-items:center;padding:var(--sp-1) 0">
              <span><b>{a.server_id}</b> · {a.tool}</span>
              <button class="btn" onClick={() => openApp(a)}>{t('mcp.app_open')}</button>
            </div>
          )}</For>
          <Show when={open()} keyed>{(s) => <AppFrame session={s} onClose={() => setOpen(null)} />}</Show>
        </Show>
      </div>
    </Show>
  )
}
