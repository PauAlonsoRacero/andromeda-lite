/** SkillLearning.jsx — Skills → «Aprender skills» (NEW-01, NEW-20, NEW-26, NEW-63).
 * Sesión visible: la persona elige conversaciones, consiente, y ve qué se lee, qué patrón aparece y qué se propone; puede
 * excluir, fijar un foco o parar (la sesión avanza paso a paso desde aquí: parar = no se piden más pasos y el servidor la cierra).
 * Propuestas con evaluación y diff; aprobar (casilla explícita) las deja «a prueba»; la lista de prueba muestra usos,
 * recomendación, promover (solo si está lista), revertir y la corrección de la persona. Nada se activa sin aprobación. */
import { createSignal, onMount, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { diffLines, trialKey, logLine, shouldStep, approveBody } from '../services/skilllearning.js'

const API = '/api/skill-learning'
const small = 'font-size:var(--fs-xs)'
const COLOR = { add: 'var(--text-1);background:var(--inset-surface)', del: 'var(--text-3);text-decoration:line-through', hdr: 'var(--text-3)', ctx: 'var(--text-2)' }

export default function SkillLearning(props) {
  const [convs, setConvs] = createSignal([])
  const [pick, setPick] = createSignal([])
  const [consent, setConsent] = createSignal(false)
  const [focus, setFocus] = createSignal('')
  const [sess, setSess] = createSignal(null)
  const [data, setData] = createSignal({ proposals: [], trials: [] })
  const [ack, setAck] = createSignal({})
  const [ok, setOk] = createSignal({})
  const [rep, setRep] = createSignal('')
  const [msg, setMsg] = createSignal('')
  let parada = false

  const cargar = async () => { try { setData((await axios.get(API)).data) } catch { /* sin datos */ } }
  onMount(async () => {
    cargar()
    try { setConvs(((await axios.get('/api/chats')).data.conversations || []).slice(0, 30)) } catch { setConvs([]) }
  })
  const fallo = (e) => setMsg(errorMessage(e))

  async function empezar() {
    parada = false; setMsg('')
    try {
      let s = (await axios.post(API + '/sessions', { conversations: pick(), consent: consent(), focus: focus() })).data
      setSess(s)
      while (shouldStep(s, parada)) {
        s = (await axios.post(`${API}/sessions/${s.id}/step`)).data
        if (!parada) setSess(s)
      }
      cargar()
    } catch (e) { if (!parada) fallo(e) }
  }
  async function parar() {
    parada = true
    try { setSess((await axios.post(`${API}/sessions/${sess().id}/stop`)).data) } catch (e) { fallo(e) }
  }
  async function excluir(conv) {
    try { setSess((await axios.post(`${API}/sessions/${sess().id}/steer`, { exclude: [conv] })).data) } catch (e) { fallo(e) }
  }
  async function aprobar(p) {
    try { await axios.post(`${API}/proposals/${p.id}/approve`, approveBody(!!ack()[p.id])); props.onChanged?.(); cargar() } catch (e) {
      const d = e.response?.data
      setMsg(errorMessage(e) + (d?.problems ? ': ' + d.problems.join('; ') : ''))
    }
  }
  const post = async (u, b) => { try { await axios.post(API + u, b); props.onChanged?.(); cargar() } catch (e) { fallo(e) } }
  async function reparar() {
    try {
      const d = (await axios.post(API + '/repair', { skill_id: rep() })).data
      setMsg(d.proposal ? '' : t('learn.no_repair') + ' (' + d.reason + ')'); cargar()
    } catch (e) { fallo(e) }
  }
  const pendientes = () => (data().proposals || []).filter((p) => p.status === 'proposed')
  const toggle = (id) => setPick(pick().includes(id) ? pick().filter((x) => x !== id) : [...pick(), id])

  return (
    <div data-testid="skill-learning" style="margin-top:var(--sp-3);border-top:1px solid var(--glass-border);padding-top:var(--sp-3);display:flex;flex-direction:column;gap:var(--sp-2)">
      <b style="font-size:var(--fs-sm)">{t('learn.title')}</b>
      <span style={small + ';color:var(--text-3)'}>{t('learn.desc')}</span>
      <div style="display:flex;flex-wrap:wrap;gap:var(--sp-1);max-height:120px;overflow-y:auto">
        <For each={convs()}>{(c) => (
          <label style={small + ';display:flex;gap:var(--sp-1);align-items:center'}>
            <input type="checkbox" checked={pick().includes(c.id)} onChange={() => toggle(c.id)} /> {c.title || c.id}
          </label>
        )}</For>
      </div>
      <div style="display:flex;gap:var(--sp-2);flex-wrap:wrap;align-items:center">
        <input aria-label={t('learn.focus')} placeholder={t('learn.focus')} value={focus()} onInput={(e) => setFocus(e.target.value)}
               class="input" style={small + ';flex:1;min-width:120px'} />
        <label style={small + ';display:flex;gap:var(--sp-1);align-items:center'}>
          <input type="checkbox" checked={consent()} onChange={(e) => setConsent(e.target.checked)} /> {t('learn.consent')}
        </label>
        <button class="btn btn-glass" style={small} disabled={!consent() || !pick().length || sess()?.state === 'running'} onClick={empezar}>{t('learn.start')}</button>
        <Show when={sess()?.state === 'running'}><button class="btn btn-ghost" style={small} onClick={parar}>{t('learn.stop')}</button></Show>
      </div>
      <Show when={sess()}>
        <ol aria-live="polite" style={small + ';margin:initial;padding-left:var(--sp-5);color:var(--text-2);max-height:160px;overflow-y:auto'}>
          <For each={sess().log}>{(e) => {
            const [k, det] = logLine(e)
            return (
              <li>{t(k)} {det}
                <Show when={e.kind === 'reading' && sess().state === 'running'}>
                  <button class="btn btn-ghost" style={small + ';padding-block:initial;padding-inline:var(--sp-1)'} onClick={() => excluir(e.conv)}>{t('learn.exclude')}</button>
                </Show>
              </li>
            )
          }}</For>
        </ol>
      </Show>
      <Show when={msg()}><div role="status" style={small + ';color:var(--text-3)'}>{msg()}</div></Show>

      <Show when={pendientes().length}>
        <b style={small}>{t('learn.proposals')}</b>
        <For each={pendientes()}>{(p) => (
          <div class="card" style="padding:var(--sp-3);display:flex;flex-direction:column;gap:var(--sp-2)">
            <b style={small}>{p.payload.name}</b>
            <span style={small + ';color:var(--text-3)'}>{p.payload.description}</span>
            <Show when={p.evaluation.problems.length}>
              <ul role="alert" style={small + ';margin:initial;padding-left:var(--sp-5);color:var(--text-2)'}><For each={p.evaluation.problems}>{(x) => <li>{x}</li>}</For></ul>
            </Show>
            <pre style={small + ';margin:initial;max-height:200px;overflow:auto;white-space:pre-wrap;font-family:var(--font-mono, monospace)'}>
              <For each={diffLines(p.payload.diff)}>{(l) => <div style={'color:' + COLOR[l.kind]}>{l.text}</div>}</For>
            </pre>
            <Show when={(p.payload.capability || []).length}>
              <label style={small + ';display:flex;gap:var(--sp-1)'}><input type="checkbox" checked={!!ack()[p.id]} onChange={(e) => setAck({ ...ack(), [p.id]: e.target.checked })} />
                {t('learn.cap_ack')}: {p.payload.capability.join(', ')}</label>
            </Show>
            <label style={small + ';display:flex;gap:var(--sp-1)'}><input type="checkbox" checked={!!ok()[p.id]} onChange={(e) => setOk({ ...ok(), [p.id]: e.target.checked })} /> {t('learn.approve')}</label>
            <div style="display:flex;gap:var(--sp-2)">
              <button class="btn btn-glass" style={small} disabled={!ok()[p.id] || !p.evaluation.passed} onClick={() => aprobar(p)}>{t('skills.save')}</button>
              <button class="btn btn-ghost" style={small} onClick={() => post(`/proposals/${p.id}/reject`)}>{t('learn.reject')}</button>
            </div>
          </div>
        )}</For>
      </Show>

      <div style="display:flex;gap:var(--sp-2);align-items:center;flex-wrap:wrap">
        <b style={small}>{t('learn.trials')}</b>
        <button class="btn btn-ghost" style={small} onClick={() => post('/trials/sweep')}>{t('learn.sweep')}</button>
        <select aria-label={t('learn.repair')} class="input" style={small} value={rep()} onChange={(e) => setRep(e.target.value)}>
          <option value="" />
          <For each={(props.skills || []).filter((s) => s.user_created)}>{(s) => <option value={s.id}>{s.id}</option>}</For>
        </select>
        <button class="btn btn-ghost" style={small} disabled={!rep()} onClick={reparar}>{t('learn.repair')}</button>
      </div>
      <For each={data().trials || []}>{(tr) => (
        <div style={small + ';display:flex;gap:var(--sp-2);align-items:center;flex-wrap:wrap'}>
          <span>{tr.skill_id}</span><span style="color:var(--text-3)">{t(trialKey(tr.status))} · +{tr.ok_w} −{tr.fail_w}</span>
          <Show when={tr.status === 'trial' || tr.status === 'ready'}>
            <button class="btn btn-ghost" style={small} onClick={() => post(`/trials/${tr.skill_id}/feedback`, { ok: true })}>{t('learn.good')}</button>
            <button class="btn btn-ghost" style={small} onClick={() => post(`/trials/${tr.skill_id}/feedback`, { ok: false })}>{t('learn.bad')}</button>
          </Show>
          <Show when={tr.status === 'ready'}><button class="btn btn-glass" style={small} onClick={() => post(`/trials/${tr.skill_id}/promote`, { approved: true })}>{t('learn.promote')}</button></Show>
          <Show when={['trial', 'ready', 'promoted'].includes(tr.status)}>
            <button class="btn btn-ghost" style={small} onClick={() => post(`/trials/${tr.skill_id}/revert`)}>{t('learn.revert')}</button>
          </Show>
        </div>
      )}</For>
    </div>
  )
}
