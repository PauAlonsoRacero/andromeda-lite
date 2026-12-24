/** WorkflowBuilder.jsx — NEW-52 (editor visual de NEW-25), con el ahorro medido (NEW-28) y la curación en git (NEW-27).
 * Cada paso es una tarjeta; condiciones, bucles y ramas paralelas anidan sus pasos. Lo que se guarda es el formato textual
 * versionado del servidor (services/workflows.js): no hay otro formato ni otro motor. «Simular» llama al mismo motor sin efectos.
 * Guardar crea una versión nueva en borrador; activar exige validar y lo hace la persona. */
import { createSignal, onMount, For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import '../styles/workflows.css'
import {
  STEP_TYPES, COND_OPS, blankStep, allIds, toDefinition, fromDefinition, localProblems, removeAt, move,
  sampleInputs, adviceKey, parseLines, formatLines, parseInputs, formatInputs, getAt,
} from '../services/workflows.js'

const J = { 'Content-Type': 'application/json' }
async function call(u, method = 'GET', body) {
  try {
    const r = await fetch(u, { method, headers: J, body: body === undefined ? undefined : JSON.stringify(body) })
    return { ok: r.ok, d: await r.json().catch(() => ({})) }
  } catch { return { ok: false, d: { error_key: 'err.no_connection' } } }
}
const errText = (d) => (d?.error_key ? t(d.error_key) : '') || d?.detail || ''

export default function WorkflowBuilder(props) {
  const [lista, setLista] = createSignal([])
  const [m, setM] = createSignal(null)
  const [det, setDet] = createSignal(null)
  const [probs, setProbs] = createSignal([])
  const [sim, setSim] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [skill, setSkill] = createSignal(props.target?.modType==='proposal' ? props.target.id : '')
  const [git, setGit] = createSignal(null)
  const [diff, setDiff] = createSignal(null)

  const cargar = async () => { setLista((await call('/api/workflows')).d.workflows || []); setGit((await call('/api/learning/user')).d) }
  onMount(() => {
    cargar()
    if (props.target?.modType==='workflow') abrir(props.target.id)
  })

  const abrir = async (id) => {
    const { ok, d } = await call(`/api/workflows/${encodeURIComponent(id)}`)
    if (!ok) { setMsg(errText(d)); return }
    setDet(d); setM(fromDefinition(d.versions[d.versions.length - 1].definition)); setProbs([]); setSim(null); setMsg('')
  }
  const nuevo = () => { setDet(null); setM({ meta: { id: 'wf-nuevo', name: 'wf-nuevo' }, inputs: [], nodes: [], result: [] }); setProbs([]); setSim(null) }
  const proponer = async () => {
    const { ok, d } = await call('/api/workflows/propose', 'POST', { skill: skill().trim() })
    setMsg(ok ? '' : errText(d) + (d.detail ? ` (${d.detail})` : ''))
    if (ok) { await cargar(); abrir(d.workflow) }
  }
  /** Cambia el modelo con una copia (las listas anidadas se editan por ruta). */
  const editar = (fn) => { const c = structuredClone(m()); fn(c); setM(c); setSim(null) }
  const def = () => { const x = m(); return toDefinition(x.meta, x.inputs, x.nodes, x.result) }
  const comprobar = async () => {
    const local = localProblems(def())
    const { d } = await call('/api/workflows/check', 'POST', { definition: def() })
    const todos = [...local, ...(d.problems || [])]
    setProbs(todos); setMsg(todos.length ? '' : t('wf.ok'))
    return !todos.length
  }
  const simular = async () => {
    if (!(await comprobar())) return
    const { d } = await call('/api/workflows/simulate', 'POST', { definition: def(), inputs: sampleInputs(m().inputs) })
    setSim(d)
  }
  const guardar = async () => {
    if (!(await comprobar())) return
    const { ok, d } = await call(`/api/workflows/${encodeURIComponent(m().meta.id)}`, 'PUT', { definition: def(), origin: 'editor' })
    if (!ok) { setMsg(errText(d)); setProbs(d.problems || []); return }
    await cargar(); abrir(m().meta.id)
  }
  const accion = async (v, que) => {
    const { ok, d } = await call(`/api/workflows/${encodeURIComponent(m().meta.id)}/${que}`, 'POST', { version: v.version, inputs: sampleInputs(m().inputs) })
    setMsg(ok ? (que === 'approve' ? t(adviceKey(d.advice)) : t('wf.ok')) : errText(d))
    abrir(m().meta.id)
  }
  const gitHacer = async (u, body) => { const { ok, d } = await call(u, 'POST', body); if (!ok) setMsg(errText(d)); setDiff(null); cargar(); return ok ? d : null }
  const aGit = async () => {
    const r = await gitHacer('/api/learning/user/runs', {})
    if (r) gitHacer(`/api/learning/user/runs/${r.run_id}/snapshot`, { workflow: m().meta.id })
  }
  const verDiff = async (p) => setDiff({ id: p.run_id, text: (await call(`/api/learning/user/runs/${p.run_id}/diff`)).d.diff || '' })

  const malos = () => new Set(probs().map((p) => p.step))
  const ahorro = () => det()?.savings

  function NodeList(props) {
    const nodos = () => getAt(m(), props.path) || []
    const [tipo, setTipo] = createSignal('tool')
    return (
      <div class="wfb-list">
        <For each={nodos()}>{(n, i) => (
          <div class={'wfb-node' + (malos().has(n.id) ? ' wfb-bad' : '')} data-testid={'wf-node-' + n.id}>
            <div class="wfb-head">
              <input class="input wfb-id" aria-label={t('wf.id')} value={n.id} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].id = e.currentTarget.value.trim() })} />
              <span class="wfb-type">{t('wf.t_' + n.type)}</span>
              <span class="wfb-tools">
                <button class="btn btn-ghost" aria-label={t('studio.up')} title={t('studio.up')} onClick={() => editar((c) => { const l = getAt(c, props.path); l.splice(0, l.length, ...move(l, i(), -1)) })}>↑</button>
                <button class="btn btn-ghost" aria-label={t('studio.down')} title={t('studio.down')} onClick={() => editar((c) => { const l = getAt(c, props.path); l.splice(0, l.length, ...move(l, i(), 1)) })}>↓</button>
                <button class="btn btn-ghost" aria-label={t('common.delete')} title={t('common.delete')} onClick={() => editar((c) => { const l = getAt(c, props.path); l.splice(0, l.length, ...removeAt(l, i())) })}>✕</button>
              </span>
            </div>
            <Show when={malos().has(n.id)}><p class="wfb-warn" role="alert">{t('wf.problem')}: {probs().filter((p) => p.step === n.id).map((p) => p.code).join(', ')}</p></Show>
            <Show when={n.type === 'tool'}>
              <input class="input" aria-label={t('wf.t_tool')} placeholder="read_file" value={n.tool} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].tool = e.currentTarget.value.trim() })} />
              <textarea class="input" rows="2" aria-label={t('wf.args')} placeholder={t('wf.args')} value={formatLines(n.args)} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].args = parseLines(e.currentTarget.value) })} />
            </Show>
            <Show when={n.type === 'agent' || n.type === 'approval'}>
              <textarea class="input" rows="2" aria-label={t('wf.prompt')} placeholder={t('wf.prompt')} value={n.type === 'agent' ? n.prompt : n.message}
                onChange={(e) => editar((c) => { getAt(c, props.path)[i()][n.type === 'agent' ? 'prompt' : 'message'] = e.currentTarget.value })} />
            </Show>
            <Show when={n.type === 'condition'}>
              <div class="wfb-row">
                <input class="input" aria-label={t('wf.t_condition')} placeholder="{{inputs.x}}" value={n.cond.left} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].cond.left = e.currentTarget.value })} />
                <select class="input" aria-label={t('wf.t_condition')} value={n.cond.op} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].cond.op = e.currentTarget.value })}>
                  <For each={COND_OPS}>{(o) => <option value={o}>{o}</option>}</For>
                </select>
                <input class="input" aria-label={t('wf.t_condition')} value={n.cond.right} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].cond.right = e.currentTarget.value })} />
              </div>
              <p class="wfb-sub">{t('wf.then')}</p><NodeList path={[...props.path, i(), 'then']} />
              <p class="wfb-sub">{t('wf.else')}</p><NodeList path={[...props.path, i(), 'else']} />
            </Show>
            <Show when={n.type === 'loop'}>
              <div class="wfb-row">
                <input class="input" aria-label={t('wf.t_loop')} placeholder="{{inputs.lista}}" value={n.over} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].over = e.currentTarget.value })} />
                <input class="input wfb-num" type="number" min="1" max="50" aria-label={t('wf.t_loop')} value={n.max_iter} onChange={(e) => editar((c) => { getAt(c, props.path)[i()].max_iter = Number(e.currentTarget.value) })} />
              </div>
              <NodeList path={[...props.path, i(), 'steps']} />
            </Show>
            <Show when={n.type === 'parallel'}>
              <For each={n.branches}>{(_, b) => <div class="wfb-branch"><NodeList path={[...props.path, i(), 'branches', b()]} /></div>}</For>
            </Show>
          </div>
        )}</For>
        <div class="wfb-row">
          <select class="input" aria-label={t('wf.add')} value={tipo()} onChange={(e) => setTipo(e.currentTarget.value)}>
            <For each={STEP_TYPES}>{(s) => <option value={s}>{t('wf.t_' + s)}</option>}</For>
          </select>
          <button class="btn btn-ghost" onClick={() => editar((c) => { const l = getAt(c, props.path); l.push(blankStep(tipo(), allIds(c.nodes))) })}>+ {t('wf.add')}</button>
        </div>
      </div>
    )
  }

  return (
    <div class="wfb sheet-card" data-testid="workflow-builder">
      <h4 class="section-title sec-h">{t('wf.title')}</h4>
      <p class="section-sub">{t('wf.desc')}</p>
      <div class="wfb-row">
        <For each={lista()}>{(w) => (
          <button class={'btn btn-ghost' + (w.valid ? '' : ' wfb-bad')} onClick={() => abrir(w.id)}>{w.name}{w.active ? ' · ' + t('wf.st_active') : ''}</button>
        )}</For>
        <button class="btn btn-ghost" aria-label={t('wf.add')} title={t('wf.add')} onClick={nuevo}>+</button>
      </div>
      <div class="wfb-row">
        <input class="input" aria-label={t('wf.from_skill')} placeholder={t('wf.from_skill')} value={skill()} onInput={(e) => setSkill(e.currentTarget.value)} />
        <button class="btn btn-glass" disabled={!skill().trim()} onClick={proponer}>{t('wf.from_skill')}</button>
      </div>
      <Show when={msg()}><p class="wfb-msg" role="status">{msg()}</p></Show>
      <Show when={m()}>
        <div class="wfb-row">
          <input class="input" aria-label={t('wf.id')} value={m().meta.id} disabled={!!det()} onChange={(e) => editar((c) => { c.meta.id = e.currentTarget.value.trim() })} />
          <input class="input" aria-label={t('wf.title')} value={m().meta.name || ''} onChange={(e) => editar((c) => { c.meta.name = e.currentTarget.value })} />
        </div>
        <textarea class="input" rows="2" aria-label={t('wf.inputs')} placeholder={t('wf.inputs')} value={formatInputs(m().inputs)}
          onChange={(e) => editar((c) => { c.inputs = parseInputs(e.currentTarget.value) })} />
        <NodeList path={['nodes']} />
        <textarea class="input" rows="1" aria-label={t('wf.result')} placeholder={t('wf.result')} value={formatLines(m().result)}
          onChange={(e) => editar((c) => { c.result = parseLines(e.currentTarget.value) })} />
        <div class="wfb-row">
          <button class="btn btn-ghost" onClick={comprobar}>{t('wf.check')}</button>
          <button class="btn btn-ghost" data-testid="wf-simulate" onClick={simular}>{t('wf.simulate')}</button>
          <button class="btn btn-glass" onClick={guardar}>{t('wf.save')}</button>
          <Show when={det()}><button class="btn btn-ghost" onClick={aGit}>{t('wf.git_propose')}</button></Show>
        </div>
        <Show when={sim()}>
          <ol class="wfb-trace">
            <For each={sim().trace || []}>{(e) => <li>{e.step} · {t('wf.t_' + e.type)}{e.tool ? ' ' + e.tool : ''}{e.decision ? ' · ' + e.decision : ''}</li>}</For>
          </ol>
          <p class="wfb-msg">{sim().status}</p>
        </Show>
        <Show when={det()}>
          <ul class="wfb-versions">
            <For each={det().versions}>{(v) => (
              <li>v{v.version} · {t('wf.st_' + v.status)}
                <Show when={v.status === 'draft'}><button class="btn btn-ghost" onClick={() => accion(v, 'validate')}>{t('wf.validate')}</button></Show>
                <Show when={v.status === 'validated' || (v.status === 'retired' && v.approved_by)}><button class="btn btn-ghost" onClick={() => accion(v, v.status === 'retired' ? 'rollback' : 'approve')}>{t('wf.approve')}</button></Show>
              </li>
            )}</For>
          </ul>
          <Show when={ahorro()}>
            <p class="wfb-msg" data-testid="wf-savings">
              {t(adviceKey(ahorro().recommendation))}
              <Show when={ahorro().metrics.tokens.saving_per_use !== null}> · {t('wf.saving')}: {ahorro().metrics.tokens.saving_per_use} tok ({t('wf.q_' + ahorro().metrics.tokens.quality)})</Show>
              <Show when={ahorro().metrics.tokens.breakeven_uses}> · {t('wf.breakeven')}: {ahorro().metrics.tokens.breakeven_uses}</Show>
            </p>
          </Show>
        </Show>
      </Show>
      <h4 class="section-title sec-h">{t('wf.git')}</h4>
      <Show when={git()?.exists} fallback={<button class="btn btn-ghost" disabled={git() && git().git === false} onClick={() => gitHacer('/api/learning/user/init')}>{t('wf.git_init')}</button>}>
        <ul class="wfb-versions">
          <For each={git().proposals}>{(p) => (
            <li>{p.run_id} · {t(p.status === 'open' ? 'wf.st_draft' : p.status === 'merged' ? 'wf.git_merged' : 'wf.st_rejected')} · {p.files.join(', ')}
              <Show when={p.status === 'open'}>
                <button class="btn btn-ghost" onClick={() => verDiff(p)}>{t('wf.git_diff')}</button>
                <button class="btn btn-ghost" onClick={() => gitHacer(`/api/learning/user/runs/${p.run_id}/approve`)}>{t('wf.git_merge')}</button>
                <button class="btn btn-ghost" onClick={() => gitHacer(`/api/learning/user/runs/${p.run_id}/reject`)}>{t('wf.git_reject')}</button>
              </Show>
            </li>
          )}</For>
          <For each={(git().log || []).filter((c) => c.merge)}>{(c) => (
            <li>{c.subject} <button class="btn btn-ghost" onClick={() => gitHacer('/api/learning/user/revert', { commit: c.commit })}>{t('wf.git_revert')}</button></li>
          )}</For>
        </ul>
        <Show when={diff()}><pre class="wfb-diff">{diff().text}</pre></Show>
      </Show>
    </div>
  )
}
