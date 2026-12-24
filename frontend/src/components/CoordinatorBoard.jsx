import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
import { projectTopic } from '../stores/chat.js'
import { topicLines } from '../services/work17.js'
import { pollWhileVisible } from '../services/poll.js'
/**
 * CoordinatorBoard.jsx — PMN-011/012: bandeja del coordinador de proyecto (opt-in) y tablero Overview con «Esperando por ti».
 * El estado sale del backend (TaskRepository + RunStore), no del relato del modelo. Aquí NO hay botón que apruebe acciones de
 * herramientas: «abrir aprobación» solo lleva a la tarjeta real. Montaje (App.jsx) fuera de este cambio: <CoordinatorBoard projectId onOpenApproval />.
 */
import { createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { visibleGroups, flags, costLabel, actionRequest, blockKey, countsMatch } from '../services/coordinator.js'

export default function CoordinatorBoard(props) {
  const [board, setBoard] = createSignal(null)
  const [text, setText] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const base = () => `/api/coordinator/${encodeURIComponent(props.projectId)}`
  async function load() {
    try { setBoard((await axios.get(`${base()}/board`)).data) } catch (e) { setMsg(errorMessage(e)) }
  }
  const [busy,setBusy]=createSignal(false)
  let timer
  onMount(() => { load(); timer = pollWhileVisible(load, 5000) })
  onCleanup(() => timer?.())
  const [switching,setSwitching] = createSignal(false)
  let drag, skipClick=false
  function beginDrag(e){
    if (!e.isPrimary || e.button!==0 || e.currentTarget.disabled) return
    skipClick=false
    drag={id:e.pointerId,x:e.clientX,on:!!board()?.enabled,moved:false}
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  function moveDrag(e){
    if (drag?.id!==e.pointerId) return
    const dx=e.clientX-drag.x
    if (!drag.moved && Math.abs(dx)<3) return
    drag.moved=true
    drag.offset=Math.max(0,Math.min(14,(drag.on?14:0)+dx))
    e.currentTarget.style.setProperty('--pj17-offset',drag.offset+'px')
  }
  function finishDrag(e){
    if (drag?.id!==e.pointerId) return
    const finished=drag
    drag=null
    e.currentTarget.style.removeProperty('--pj17-offset')
    if (!finished.moved || e.type!=='pointerup') return
    skipClick=true
    const next=finished.offset>=7
    if (next!==!!board()?.enabled) toggle(next)
  }
  function handleClick(e){
    if (skipClick && e.detail>0) e.preventDefault()
    skipClick=false
  }
  async function toggle(on) {
    if(switching())return
    setSwitching(true)
    if(on && !await ask(t('pmn.coord.enable')+' — '+t('pj.coord_note'))) {
      setSwitching(false)
      return
    }
    try { await axios.post(`${base()}/enable`, { enabled: on }); await load() } catch (e) { setMsg(errorMessage(e)) } finally { setSwitching(false) }
  }
  async function send() {
    const topics=topicLines(text())
    if(!topics.length || busy())return
    const pid=props.projectId
    setBusy(true);setMsg('')
    try {
      for(const topic of topics) {
        if(props.projectId!==pid)return
        const result=(await axios.post('/api/coordinator/'+encodeURIComponent(pid)+'/message',{text:topic})).data
        if(!result.inbox_id)throw new Error(t('err.retry'))
        projectTopic(pid,topic,result.task_id||result.inbox_id)
        setText(topicLines(text()).filter(line=>line!==topic).join('\n'))
        props.onCreated?.()
      }
      setText('');toast.success(t('u4.created'));await load()
    } catch(e){setMsg(errorMessage(e))}
    finally {setBusy(false)}
  }
  async function act(action) {
    const req = actionRequest(props.projectId, action)
    if (!req) return
    if (req.navigate) { props.onOpenApproval && props.onOpenApproval(req.navigate); return }
    try { await axios({ method: req.method, url: req.url, data: req.body }); load() } catch (e) { setMsg(errorMessage(e)) }
  }
  return (
    <div class="sheet-card" data-testid="coordinator-board" style={{ background: 'var(--u4-surface)', color: 'var(--text-1)', 'border-radius': '12px', padding: '16px' }}>
      <p class="section-sub">{t('pmn.coord.sub')}</p>
      <label><input class="pj17-switch"
        onPointerDown={beginDrag} onPointerMove={moveDrag} onPointerUp={finishDrag}
        onPointerCancel={finishDrag} onLostPointerCapture={finishDrag} onClick={handleClick}
        type="checkbox" role="switch" disabled={!board()||switching()} checked={board()?.enabled} onChange={e => {e.currentTarget.checked=!!board()?.enabled;toggle(!board()?.enabled)}} /> {t('pmn.coord.enable')}</label>
      <Show when={board()?.enabled} fallback={<p class="section-sub">{t('pmn.coord.off_note')}</p>}>
        <div style={{ display: 'flex', gap: '8px', margin: '10px 0' }}>
          <div class="u4-topics">
            <label>{t('u4.topics')}<textarea disabled={busy()} rows="3" value={text()} onInput={e=>setText(e.currentTarget.value)}/></label>
            <For each={topicLines(text())}>{topic=><small>↳ {topic.slice(0,96)}</small>}</For>
            <button class="ui-btn" disabled={busy()||!topicLines(text()).length} onClick={send}>{busy()?'…':t('u4.distribute')} · {topicLines(text()).length}</button>
          </div>
        </div>
        <Show when={board()?.continuity?.suspended}><p class="section-sub" role="status">{t('pmn.coord.paused_note')}</p></Show>
        <Show when={(board()?.waiting_for_you || []).length}>
          <h5 data-testid="waiting-for-you">{t('pmn.coord.waiting_title')} ({board().waiting_for_you.length})</h5>
          <ul>
            <For each={board().waiting_for_you}>{w => (
              <li><span>{w.title}</span><button class="ui-btn sm" onClick={() => act(w.action)}>{t(blockKey(w.kind))}</button></li>
            )}</For>
          </ul>
        </Show>
        <Show when={board() && !countsMatch(board())}><p class="section-sub" role="alert">{t('pmn.coord.mismatch')}</p></Show>
        <For each={board() ? visibleGroups(board()) : []}>{g => (
          <details class="u4-group">
            <summary>{t(g.key)} · {g.cards.length}</summary><div class="disclosure-grid"><div>
            <For each={g.cards}>{c => (
              <article style={{ border: '1px solid var(--border)', 'border-radius': '8px', padding: '8px', margin: '6px 0' }}>
                <strong>{c.title}</strong>
                <div>
                  <For each={flags(c)}>{f => <span style={{ opacity: f.on ? 1 : 0.4, 'margin-right': '10px' }}>{f.on ? '●' : '○'} {t(f.key)}</span>}</For>
                  <span>{costLabel(c.cost) || t('pmn.coord.cost_unknown')}</span>
                </div>
                <Show when={c.note}><small>{c.note}</small></Show>
                <Show when={c.next_block}><div><small>{t(blockKey(c.next_block.kind))}</small></div></Show>
              </article>
            )}</For>
          </div></div></details>
        )}</For>
      </Show>
      <Show when={msg()}><p class="section-sub" role="status">{msg()}</p></Show>
    </div>
  )
}
