/**
 * AgentsPane.jsx — El equipo de agentes de Andromeda Code: qué modelo usa cada papel, cuándo pregunta, qué agentes y ajustes trae el proyecto a la
 * espera de tu visto bueno y qué recuerda de la carpeta. Aprobar vale para lo que se ve: si el archivo cambia, se vuelve a pedir.
 */
import { For, Show, createResource, createSignal } from 'solid-js'
import axios from 'axios'
import Dropdown from './Dropdown.jsx'
import Icon from './Icon.jsx'
import { Toggle } from './SettingControls.jsx'
import { agentName } from './AgentTeam.jsx'
import { tp } from '../services/pmnText.js'
import { errorMessage } from '../services/errors.js'
import { ROLES, approvals, roleOptions } from '../services/agentSettings.js'
import '../styles/threads.css'

const get = (url) => axios.get(url).then(r => r.data)

export default function AgentsPane(props) {
  const base = () => `/api/code/folders/${props.folderId}`
  const [cfg, { mutate }] = createResource(() => get('/api/code/agent-settings'))
  const [team, teamCtl] = createResource(() => props.folderId, () => get(`${base()}/agents`))
  const [layers, layersCtl] = createResource(() => props.folderId, () => get(`${base()}/settings`))
  const [memory, memoryCtl] = createResource(() => !props.incognito?.() && props.folderId, () => get(`${base()}/memory`))
  const [error, setError] = createSignal('')
  const [open, setOpen] = createSignal(null)
  const run = async (job) => { setError(''); try { return await job() } catch (e) { setError(errorMessage(e)) } }
  const save = (change) => run(async () => { const r = await axios.put('/api/code/agent-settings', change); mutate({ ...cfg(), ...r.data }) })
  const approve = (a) => run(async () => {
    await axios.post(`${base()}${a.url}`, { ...a.body, confirm: true })
    teamCtl.refetch(); layersCtl.refetch()
  })
  const trust = (on) => run(async () => { await axios.post(`${base()}/trust`, { trusted: on }); teamCtl.refetch(); layersCtl.refetch() })
  const forget = (path) => run(async () => { await axios.delete(`${base()}/memory`, { data: { path, confirm: true } }); memoryCtl.refetch() })
  const waiting = () => approvals(team.latest, layers.latest, tp)
  const active = () => (team.latest?.agents || []).filter(a => a.state === 'active')
  return (
    <div class="ctx-pane agp" data-testid="agents-pane">
      <Show when={error()}><p class="code-note" role="alert">{error()}</p></Show>
      <Show when={waiting().length}>
        <section data-testid="agents-waiting">
          <h3>{tp('pmn.ag_wait')}</h3>
          <For each={waiting()}>{(a) => (
            <div class="agp-wait">
              <div><b>{a.title}</b><small>{a.detail}</small><Show when={a.changed}><small>{tp('pmn.ag_changed')}</small></Show></div>
              <button type="button" class="code-undo" data-testid={`agents-approve-${a.id}`} onClick={() => approve(a)}>{tp('pmn.ag_ok')}</button>
            </div>
          )}</For>
        </section>
      </Show>
      <Show when={cfg()}>
        <section>
          <h3 title={tp('pmn.ag_models_note')}>{tp('pmn.ag_models')}</h3>
          <For each={ROLES}>{(role) => (
            <div class="agp-row" data-testid={`agents-model-${role}`}>
              <span>{tp(`pmn.ag_${role}`)}</span>
              <Dropdown plain align="right" width="auto" value={cfg().models[role]} options={roleOptions(cfg(), role, tp('pmn.ag_same'))} ariaLabel={`${tp('pmn.ag_models')}: ${tp(`pmn.ag_${role}`)}`}
                onPick={(m) => save({ models: { [role]: m } })} />
            </div>
          )}</For>
        </section>
        <section>
          <div class="agp-row"><span>{tp('pmn.ag_trust')}<small>{tp('pmn.ag_trust_note')}</small></span><Toggle checked={!!team.latest?.trusted} label={tp('pmn.ag_trust')} onChange={trust} /></div>
          <div class="agp-row"><span>{tp('pmn.ag_gate')}</span><Toggle checked={cfg().plan_gate} label={tp('pmn.ag_gate')} onChange={(v) => save({ plan_gate: v })} /></div>
          <div class="agp-row"><span>{tp('pmn.ag_pages')}<Show when={!cfg().browser}><small>{tp('pmn.ag_nobrowser')}</small></Show></span>
            <Toggle checked={cfg().check_pages && cfg().browser} disabled={!cfg().browser} label={tp('pmn.ag_pages')} onChange={(v) => save({ check_pages: v })} /></div>
        </section>
      </Show>
      <Show when={active().length}>
        <section>
          <h3>{tp('pmn.ag_team')}</h3>
          <ul class="agp-list"><For each={active()}>{(a) => (
            <li title={a.description}><span>{agentName(a.name)}</span><Show when={a.source !== 'builtin'}><small>{tp(a.source === 'project' ? 'pmn.ag_project' : 'pmn.ag_user')}</small></Show></li>
          )}</For></ul>
        </section>
      </Show>
      <Show when={memory.latest?.files?.length}>
        <section data-testid="agents-memory">
          <h3>{tp('pmn.ag_mem')}</h3>
          <For each={memory.latest.files}>{(f) => (
            <div class="agp-mem">
              <button type="button" aria-expanded={open() === f.path} onClick={() => setOpen(v => (v === f.path ? null : f.path))}><Icon name="note" size={14} /><span>{f.path}</span></button>
              <button type="button" class="ui-icon-btn sm" title={tp('pmn.ag_forget')} aria-label={`${tp('pmn.ag_forget')}: ${f.path}`} onClick={() => forget(f.path)}><Icon name="trash" size={14} /></button>
              <Show when={open() === f.path}><pre>{f.text}</pre></Show>
            </div>
          )}</For>
        </section>
      </Show>
    </div>
  )
}
