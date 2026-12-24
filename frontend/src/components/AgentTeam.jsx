/**
 * AgentTeam.jsx — Los agentes entre los que el chat principal ha repartido la petición. Una fila por agente: qué hace, quién lo hace y
 * cómo va. Al abrirla se ve su actividad (la misma lista de pasos del chat) y su informe. En marcha se abre sola; al acabar se pliega.
 */
import { For, Show, createSignal } from 'solid-js'
import { lang } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { spell } from '../services/stepActivity.js'
import { AGENTS, isOver, showsReport, stepsOf } from '../services/agentTeam.js'
import { Chevron, Fold } from './ActivityCard.jsx'
import Icon from './Icon'

export const agentName = (name) => (AGENTS.includes(name) ? tp(`pmn.agent_${name}`) : name)
const MARK = { done: 'check', partial: 'warning', failed: 'close', cancelled: 'close', skipped: 'close' }

function Agent(props) {
  const a = () => props.card
  const [own, setOwn] = createSignal(null)
  const running = () => props.live && a().state === 'running'
  const steps = () => stepsOf(props.steps, a().id)
  const report = () => showsReport(props.team, a())
  const inside = () => steps().length > 0 || report() || running()
  const open = () => inside() && (own() ?? running())
  const time = () => spell(a().ms ?? (running() && a().since ? props.now - a().since : 0), lang())
  const title = () => a().title || tp(`pmn.agent_job_${a().agent}`)
  const meta = () => [agentName(a().agent), steps().length ? tp(steps().length === 1 ? 'pmn.cs_one_step' : 'pmn.team_steps').replace('{n}', steps().length) : '', time(),
    a().state === 'done' || running() ? '' : tp(`pmn.team_${isOver(a()) || props.live ? a().state : 'cancelled'}`)].filter(Boolean).join(' · ')
  return (
    <li class="team-row" data-testid="agent-card" data-agent={a().agent} data-state={a().state}>
      <button type="button" class="team-head" aria-expanded={open()} disabled={!inside()} onClick={() => setOwn(!open())}>
        <span class="team-mark" aria-hidden="true"><Show when={MARK[a().state]}>{(n) => <Icon name={n()} size={12} />}</Show></span>
        <span class="team-title">{title()}</span>
        <small class="team-meta">{meta()}</small>
        <Show when={inside()}><Chevron open={open()} /></Show>
      </button>
      <Fold open={open()}>
        <div class="act-rows">
          <Show when={steps().length || a().activity}>{props.list(steps(), a(), running() && !props.waiting)}</Show>
          <Show when={running() && a().live}><p class="team-text">{a().live}</p></Show>
          <Show when={running() && !a().live && !a().activity && !props.waiting}><p class="team-text think-text">{tp('pmn.phase.thinking')}</p></Show>
          <Show when={!running() && report()}><p class="team-text" data-testid="agent-report">{a().report}</p></Show>
        </div>
      </Fold>
    </li>
  )
}

export default function AgentTeam(props) {
  const ids = () => props.team.map(a => a.id)
  const byId = (id) => props.team.find(a => a.id === id) || {}
  return (
    <ul class="team" data-testid="agent-team" aria-label={tp('pmn.team_label')}>
      <For each={ids()}>{(id) => <Agent card={byId(id)} team={props.team} steps={props.steps} live={props.live} now={props.now} waiting={props.waiting} list={props.list} />}</For>
    </ul>
  )
}
