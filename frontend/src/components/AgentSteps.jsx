/**
 * AgentSteps.jsx — La actividad del agente, plegable, en tres niveles: arriba la frase de lo que está pensando (al acabar, cuánto trabajó);
 * dentro, lo que ha hecho por bloques, colgando de una línea; y en cada paso su tarjeta (ActivityCard) con el terminal, el comando y la
 * salida. Las imágenes creadas o vistas salen en su paso. Las aprobaciones van debajo, en línea con la acción literal.
 */
import CompactionNote from './CompactionNote.jsx'

import { createEffect, createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import { createStore, reconcile } from 'solid-js/store'
import { t, lang } from '../stores/i18n.js'
import { stepTarget } from '../services/agentRun.js'
import { tp } from '../services/pmnText.js'

import ApprovalCard from './ApprovalCard.jsx'
import ActivityCard, { Chevron, Fold, Thumbs } from './ActivityCard.jsx'
import AgentTeam from './AgentTeam.jsx'
import FileCard from './FileCard.jsx'
import { setSendRequest, dismissClaims } from '../stores/chat.js'
import Icon from './Icon'
import { chatGroupLabel, chatLabel, chatStat, displayPath, isMarker, retryPrompt, stepDomId } from '../services/stepgroups.js'
import { activityBlocks, imagesOf, phraseAt, sawImages, spell, stepOk, PHRASES } from '../services/stepActivity.js'
import { viewMode, installViewModeShortcut } from '../stores/viewmode.js'

const Ico = (p) => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{p.children}</svg>
)
const KIND_ICON = {
  files: () => <Ico><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="14 3 14 9 20 9"/></Ico>,
  write: () => <Ico><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></Ico>,
  web: () => <Ico><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></Ico>,
  memory: () => <Ico><path d="M12 3a6 6 0 0 0-6 6c0 2.2 1.2 3.7 2.2 4.8.6.7.8 1.2.8 2.2h6c0-1 .2-1.5.8-2.2 1-1.1 2.2-2.6 2.2-4.8a6 6 0 0 0-6-6z"/></Ico>,
  docs: () => <Ico><path d="M4 4h16v16H4z"/><line x1="8" y1="9" x2="16" y2="9"/><line x1="8" y1="13" x2="16" y2="13"/></Ico>,
  chats: () => <Ico><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></Ico>,
  exec: () => <Ico><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></Ico>,
  data: () => <Ico><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></Ico>,
  image: () => <Ico><path d="M3 5h18v14H3z"/><path d="M3 16l5-5 4 4 3-3 6 6"/><path d="M15.5 9h.01"/></Ico>,
  plan: () => <Ico><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/></Ico>,
}

/** Tarjeta «Archivo creado»: ver, abrir, descargar. Nunca abre el archivo por su cuenta y (16-dic) NUNCA navega la ventana de la app. */
// UI7-FILE: la tarjeta de archivo creado lleva portada (FileCard); antes era una línea de texto con tres botones.
export function OutputCards(props) {
  return <Show when={(props.outputs || []).length}><div class="fc-row"><For each={props.outputs || []}>{(o) => <FileCard file={o} />}</For></div></Show>
}

/** Tarjeta mínima de un subagente (ECO-07): perfil, estado, presupuesto y lo gastado. Sin la tarea ni el razonamiento del hijo. */
function SubagentCards(props) {
  return (
    <For each={props.items || []}>{(s) => (
      <div class="sub-card" role="status" data-testid="subagent-card" data-state={s.state}>
        <div class="sub-head"><Icon name="link" /><span>{t('sub.title').replace('{name}', s.part ? s.name + ' ' + s.part + '/' + (s.parts || 2) : s.name)}</span>
          <span class="sub-state" data-testid="subagent-state">{t('sub.' + s.state)}</span></div>
        <span class="sub-meta">{t('sub.tools').replace('{list}', s.tools.length ? s.tools.join(', ') : t('sub.no_tools'))}</span>
        <Show when={s.maxIter && s.maxTokens}><span class="sub-meta">{t('sub.budget').replace('{iter}', s.maxIter).replace('{tokens}', s.maxTokens)}</span></Show>
        <Show when={s.state !== 'running' && s.ms != null}><span class="sub-meta">{t('sub.used').replace('{ms}', Math.round(s.ms)).replace('{tokens}', s.tokens ?? 0)}</span></Show>
        <Show when={s.stop && s.state !== 'done'}><span class="sub-meta">{t('sub.stop').replace('{stop}', s.stop)}</span></Show>
      </div>
    )}</For>
  )
}

const short = (s) => { const v = String(s || ''); return v.length > 48 ? v.slice(0, 47) + '…' : v }
const base = (s) => short(String(s || '').split('/').pop())
/** Frase de lo que hace el agente AHORA, como en Claude: sale de la herramienta real que está ejecutando (evento tool_start). */
export function activityPhrase(a, waiting) {
  if (waiting) return t('ag.act_wait')
  if (!a) return t('ag.thinking')
  const x = ['read_file', 'write_file', 'edit_file', 'apply_patch', 'copy', 'move', 'delete', 'create_document', 'edit_document', 'create_presentation'].includes(a.name) ? base(a.target) : short(a.target)
  const k = {
    read_file: 'ag.act_read', list_dir: 'ag.act_read', find_files: 'ag.act_read', search_files: 'ag.act_read', read_document: 'ag.act_read', leer_documento: 'ag.act_read',
    write_file: 'ag.act_write', edit_file: 'ag.act_write', apply_patch: 'ag.act_write', copy: 'ag.act_write', move: 'ag.act_write', delete: 'ag.act_write',
    create_document: 'ag.act_doc', create_presentation: 'ag.act_doc', web_search: 'ag.act_search', fetch_url: 'ag.act_open',
    memory_write: 'ag.act_mem', memory_edit: 'ag.act_mem', memory_forget: 'ag.act_memf', memory_read: 'ag.act_memr', memory_search: 'ag.act_memr', run_command: 'ag.act_run',
  }[a.name] || 'ag.act_tool'
  return t(k).replace('{x}', k === 'ag.act_tool' ? a.name : (x || a.name))
}

const FAMILY_ICON = { run: 'exec', read: 'files', edit: 'write', web: 'web', mem: 'memory', img: 'image' }
const iconOf = (s) => (KIND_ICON[imagesOf(s).length && s.name !== 'run_command' ? 'image' : s.kind] || KIND_ICON.files)()

/** Lo que hizo un paso, en una línea. El comando va entero: lo recorta la fila, no el texto. */
function rowLabel(s) {
  if (s.name === 'run_command' && s.args?.command) return t('ag.did_run').replace('{x}', () => String(s.args.command).replace(/\s+/g, ' ').slice(0, 400))
  if (sawImages(s) && s.ok !== false) return tp('pmn.act_saw').replace('{x}', () => String(s.args?.path || '').split('/').pop())
  if (s.name === 'generate_image' && s.ok !== false) return tp('pmn.act_made')
  return chatLabel(s, t)
}

/** Título de un bloque: lo que dijo el modelo o, si no dijo nada, el recuento de lo que hizo. */
function blockLabel(b) {
  if (b.title) return b.title
  const n = b.steps.length, all = (...names) => b.steps.every(s => names.includes(s.name))
  if (b.family === 'img') return tp(b.steps.every(sawImages) ? 'pmn.act_saw_n' : 'pmn.act_imgs_n').replace('{n}', n)
  if (all('run_command')) return t('ag.did_run_n').replace('{n}', n)
  if (all('read_file')) return t('ag.did_read_n').replace('{n}', n)
  if (all('web_search')) return t('ag.did_search_n').replace('{n}', n)
  if (all('fetch_url')) return t('ag.did_open_n').replace('{n}', n)
  if (b.family === 'mem') return t('ag.did_mem_n').replace('{n}', n)
  return tp({ read: 'pmn.act_look_n', edit: 'pmn.act_edit_n', web: 'pmn.act_look_n' }[b.family] || 'pmn.act_tools_n').replace('{n}', n)
}

/** Segundo nivel: un paso. Desplegado enseña su tarjeta; si creó o vio imágenes, sus miniaturas quedan a la vista. */
function StepRow(props) {
  const s = props.s
  const [own, setOwn] = createSignal(null)                  // null = lo que diga la vista; el clic en la fila manda sobre ella
  const open = () => own() ?? !!props.verbose
  const stat = () => chatStat(s)
  const label = () => (props.group ? chatGroupLabel(props.group, t) : rowLabel(s))
  const target = () => (s.name === 'run_command' || label().endsWith(displayPath(stepTarget(s)).split('/').pop()) && !displayPath(stepTarget(s)).includes('/') ? '' : displayPath(stepTarget(s)))
  const ok = () => stepOk(s)
  return (
    <li id={s.step_id != null ? stepDomId(s.step_id) : undefined} data-step-id={s.step_id ?? undefined}>
      <button type="button" class={`ag-step${ok() ? '' : ' bad'}`} aria-expanded={open()} onClick={() => setOwn(!open())}>
        <span class="ag-ico">{iconOf(s)}</span>
        <span class="act-label">{label()}</span>
        <Show when={stat()}><span class="ag-stat"><i class="add">+{stat().add}</i><Show when={stat().del}> <i class="del">−{stat().del}</i></Show></span></Show>
        <Show when={target() && !sawImages(s)}><span class="ag-target">{target()}</span></Show>
        <Show when={!ok()}><span class="ag-state" role="img" aria-label={t('side.st_fallido')}>✕</span></Show>
        <Chevron open={open()} />
      </button>
      <Show when={imagesOf(s).length}><Thumbs paths={imagesOf(s)} media={props.media} /></Show>
      <Fold open={open()}><ActivityCard s={s} onRetry={props.live ? null : (x) => (props.onRetry || setSendRequest)(retryPrompt(x, t))} /></Fold>
    </li>
  )
}

/** Primer nivel de dentro: un bloque con título y sus pasos colgando de la línea. */
function Block(props) {
  const b = props.b
  const pics = () => (b.family === 'img' && !b.title ? b.steps.flatMap(imagesOf) : [])
  const [own, setOwn] = createSignal(null)
  const open = () => own() ?? props.auto
  const Rows = (p) => <For each={p.rows}>{(g) => (
    <Show when={!isMarker(g.items[0])} fallback={<li class="ag-marker" role="presentation">{chatLabel(g.items[0], t)}</li>}>
      <StepRow s={g.items[g.items.length - 1]} group={g.items.length > 1 ? g : null} onRetry={props.onRetry} verbose={props.verbose} live={props.live} media={props.media} />
    </Show>
  )}</For>
  return (
    <Show when={b.title || b.steps.length > 1} fallback={<Rows rows={b.rows} />}>
      <li class="act-block" data-testid="activity-block">
        <button type="button" class="act-title" aria-expanded={open()} onClick={() => setOwn(!open())}>
          <span class="act-badge">{(KIND_ICON[FAMILY_ICON[b.families.includes('run') ? 'run' : b.families[0]]] || KIND_ICON.data)()}</span>
          <span class="act-label">{blockLabel(b)}</span>
          <Show when={!b.steps.every(stepOk)}><span class="ag-state bad" role="img" aria-label={t('side.st_fallido')}>✕</span></Show>
          <Chevron open={open()} />
        </button>
        <Fold open={open()}>
          <Show when={pics().length} fallback={<ul class="ag-list act-rows"><Rows rows={b.rows} /></ul>}>
            <div class="act-rows"><Thumbs paths={[...new Set(pics())]} media={props.media} />
              <Show when={b.steps.some(s => s.ok === false)}><ul class="ag-list"><Rows rows={b.rows.filter(g => !g.ok)} /></ul></Show></div>
          </Show>
        </Fold>
      </li>
    </Show>
  )
}

/** Lo hecho, por bloques. Se reconcilia: un paso nuevo no vuelve a montar los anteriores (se perdería lo que tengas abierto y parpadearían
 *  las imágenes). props: steps, running, activity, phrase, onRetry, media. */
function ActivityList(props) {
  const [act, setAct] = createStore({ blocks: [] })
  createEffect(() => setAct('blocks', reconcile(activityBlocks((props.steps || []).map((s, i) => ({ ...s, args: { ...s.args }, id: `s${s.n ?? i}` }))), { key: 'id' })))
  return (
    <ul class="ag-list flow5-list" data-testid="activity">
      <For each={act.blocks}>{(b, i) => (
        <Block b={b} auto={viewMode() === 'verbose' || act.blocks.length === 1 || (b.family === 'img' && !b.title) || b.steps.some(s => imagesOf(s).length) || (!!props.running && i() === act.blocks.length - 1)}
          verbose={viewMode() === 'verbose'} live={!!props.running} onRetry={props.onRetry} media={props.media} />
      )}</For>
      <Show when={props.running && props.activity}>
        <li class="ag-step act-now" aria-hidden="true"><span class="ag-ico">{(KIND_ICON[props.activity.kind] || KIND_ICON.files)()}</span><span class="act-label think-text">{activityPhrase(props.activity)}</span></li>
      </Show>
    </ul>
  )
}

/** props: steps[], approvals[], running (bool), warnings[], live (bool: muestra Cancelar y Permitir/Denegar), activity, writing (ya sale texto) */
export default function AgentSteps(props) {
  installViewModeShortcut()
  const [open, setOpen] = createSignal(null)                 // null = automático: en vivo se ven los pasos y al terminar se pliegan
  // UI7-STEPS: en vivo los pasos se ven desplegados (como en Claude/Perplexity) salvo que el usuario los pliegue; al terminar quedan plegados.
  // …salvo que haya imágenes: lo que ha creado o visto se tiene que ver sin buscarlo.
  const shown = () => open() ?? (!!props.running || viewMode() === 'verbose' || (viewMode() !== 'summary' && (props.steps || []).some(s => imagesOf(s).length)))
  // Con reparto, los pasos de cada agente van en su tarjeta; aquí solo los del chat principal.
  const own = () => (props.team?.length ? (props.steps || []).filter(s => !s.agent) : props.steps || [])
  const toggle = () => setOpen(!shown())
  const n = () => own().length
  const busy = () => (props.team || []).some(a => a.state === 'running' || a.state === 'queued')
  const waiting = () => (props.approvals || []).length > 0
  const [now,setNow]=createSignal(Date.now())
  onMount(()=>{
    if(!props.live)return
    const clock=setInterval(()=>{if(!document.hidden)setNow(Date.now())},1000)
    onCleanup(()=>clearInterval(clock))
  })
  const elapsed = () => props.elapsed || (props.startedAt ? now() - props.startedAt : 0)
  const stepsLabel = () => (n() === 1 ? tp('pmn.cs_one_step') : `${n()} ${t('ag.steps')}`)
  // En vivo: una sola frase como en Claude (nada de «Trabajando…» ni contadores); mientras sale el texto, solo el recuento de pasos.
  const phase = () => tp('pmn.phase.' + (props.phase || 'thinking'))
  const phrase = () => waiting() || props.activity || !props.plan ? activityPhrase(props.activity, waiting()) : phase()
  const showPhrase = () => props.running && (!props.writing || waiting())
  // Arriba rota la frase de que está pensando; lo que hace en este momento va como última línea de la actividad.
  const musing = () => { if (busy()) return tp('pmn.team_working'); const i = phraseAt(elapsed()); return i ? tp(`pmn.act_ph_${i % PHRASES}`) : phase() }
  const title = () => showPhrase() ? (waiting() ? phrase() : musing()) : props.running ? stepsLabel()
    : elapsed() >= 1000 ? tp('pmn.act_worked').replace('{t}', spell(elapsed(), lang())) : !n() && props.team?.length ? t('ag.done') : `${t('ag.done')} · ${stepsLabel()}`
  return (
    <Show when={n() > 0 || (props.running && !props.writing) || (props.approvals || []).length || (props.claims || []).length || (props.outputs || []).length || (props.subagents || []).length || (props.team || []).length}>
      <div class="ag-wrap flow5" classList={{ 'ag-wrap-live': !!props.running }}>
        <button class="ag-head" aria-expanded={shown()} onClick={toggle} >
          <Show when={showPhrase()}><span class="think-dot" aria-hidden="true" /></Show>
          <span class="act-phrase" classList={{ 'think-text': showPhrase() }} aria-hidden={showPhrase() ? 'true' : undefined}>{title()}</span>
          <Show when={showPhrase()}><span class="sr-only" aria-live="polite">{phrase()}</span></Show>
          <Show when={props.running && spell(elapsed(), lang())}><small class="flow-time">{spell(elapsed(), lang())}</small></Show>
          <Show when={n() > 0 || props.plan}><Chevron open={shown()} /></Show>
        </button>
        <Show when={props.running && props.plan && open()}>
          <div class="run-progress">
            <ol>
              <For each={props.plan} fallback={<li data-state="active">{phase()}</li>}>{step =>
                <li data-state={step.status}>{step.key ? tp('pmn.' + step.key) : step.text}</li>
              }</For>
              <Show when={props.activity}><li data-state="active">{phrase()}</li></Show>
            </ol>
          </div>
        </Show>
        <Show when={shown() && (n() > 0 || props.activity) && (viewMode() !== 'summary' || open())}>
          <ActivityList steps={own()} running={props.running} activity={waiting() ? null : props.activity} onRetry={props.onRetry} media={props.media} />
        </Show>
        <Show when={props.team?.length}>
          <AgentTeam team={props.team} steps={props.steps} live={!!props.running} now={now()} waiting={waiting()}
            list={(steps, card, running) => <ActivityList steps={steps} running={running} activity={card.activity} onRetry={props.onRetry} media={props.media} />} />
        </Show>
        <SubagentCards items={props.subagents} />
        <For each={props.approvals || []}>{(a) => <ApprovalCard convId={props.convId} approval={a} live={props.live} onDecide={props.onDecide} />}</For>
        <For each={[...new Set(props.warnings || [])]}>{(w) => <div class="sheet-note"><Icon name="warning" /> {w}</div>}</For>
        <CompactionNote info={props.compaction} />
        <OutputCards outputs={props.outputs} />
        <Show when={!props.live && !props.dismissed && (props.claims || []).length}>
          <div class="sheet-note ag-claims" role="status">
            <For each={props.claims}>{(c) => <div><Icon name="warning" /> {t('ag.claim_unverified')} <i>«{c.text}»</i></div>}</For>
            <div class="sheet-actions" style="margin-top:6px">
              <button class="btn btn-glass" onClick={() => dismissClaims(props.messageId)}>{t('ag.claim_ignore')}</button>
              <button class="btn btn-primary" onClick={() => { dismissClaims(props.messageId); setSendRequest(props.claims[0].retry) }}>{t('ag.claim_retry')}</button>
            </div>
          </div>
        </Show>

      </div>
    </Show>
  )
}
