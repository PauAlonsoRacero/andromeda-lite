/**
 * ThreadBoard.jsx — Los hilos de la carpeta por columnas, según cómo van. Desde aquí se elige cuántos trabajan a la vez y se abre la
 * «Revisión» del que ya ha terminado.
 */
import { For, Show, createResource } from 'solid-js'
import axios from 'axios'
import { tp } from '../services/pmnText.js'
import { FLOW, boardColumns, flowKey } from '../services/threads.js'

export default function ThreadBoard(props) {
  const cols = () => boardColumns(props.rows)
  const [run, { mutate }] = createResource(async () => (await axios.get('/api/code/threads', { params: { folder: '-' } })).data.runner)
  const setParallel = async (n) => { try { mutate((await axios.put('/api/code/thread-settings', { parallel: n })).data) } catch { /* sigue el que había */ } }
  return (
    <div class="thr-board-w" data-testid="thread-board">
      <div class="thr-parallel" role="radiogroup" aria-label={tp('thr.parallel')} title={tp('thr.parallel_note')}>
        <span>{tp('thr.parallel')}</span>
        <For each={[1, 2, 3, 4]}>{(n) => <button type="button" role="radio" aria-checked={run()?.max_active === n} data-testid={`thr-parallel-${n}`} onClick={() => setParallel(n)}>{n}</button>}</For>
      </div>
      <div class="thr-board">
        <For each={FLOW}>{(k) => (
          <section data-flow={k} data-testid={`board-${k}`} aria-label={tp(`thr.flow_${k}`)}>
            <h3>{tp(`thr.flow_${k}`)}<small>{cols()[k].length || ''}</small></h3>
            <For each={cols()[k]}>{(th) => (
              <article class="thr-bcard" data-state={th.state} data-testid={`board-card-${th.id}`}>
                <button type="button" class="thr-bopen" onClick={() => props.onOpen(th, false)}>
                  <b>{th.title}</b>
                  <Show when={th.progress?.current || th.preview}><span>{th.progress?.current || th.preview}</span></Show>
                  <Show when={['blocked', 'failed', 'stopped'].includes(th.state)}><em>{tp(flowKey(th))}</em></Show>
                </button>
                <Show when={k === 'in_review'}><button type="button" class="code-undo" data-testid={`board-review-${th.id}`} onClick={() => props.onOpen(th, true)}>{tp('thr.review')}</button></Show>
              </article>
            )}</For>
          </section>
        )}</For>
      </div>
    </div>
  )
}
