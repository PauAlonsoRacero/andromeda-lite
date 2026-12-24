/**
 * CodeContext.jsx — «Contexto» de Andromeda Code: cuánta ventana del modelo usa la conversación, en qué se va y qué archivos ha tocado.
 * `ContextUse` es la versión corta que enseña el resumen del lateral.
 */
import { For, Show } from 'solid-js'
import Icon from './Icon.jsx'
import { t, lang } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { chatState, setSendRequest } from '../stores/chat.js'
import { agentRun } from '../stores/agent.js'
import { contextFiles, contextView, lastContext } from '../services/contextView.js'
import { displayPath } from '../services/stepgroups.js'

const running = () => ['starting', 'running', 'waiting_approval'].includes(agentRun().status)
export const codeContext = () => contextView(lastContext(chatState.messages, running() ? agentRun().context : null))
const num = (n) => n.toLocaleString(lang())

export function ContextUse() {
  return (
    <Show when={codeContext()} fallback={<p class="ctx-none">{tp('pmn.ctx_none')}</p>}>
      <div class="ctx-use" data-testid="context-use">
        <div class="ctx-bar" role="meter" aria-label={t('ctx.title')} aria-valuemin="0" aria-valuemax="100" aria-valuenow={codeContext().pct}>
          <For each={codeContext().parts}>{(p) => <i class={`ctx-p-${p.key}`} style={{ width: `${p.pct}%` }} />}</For>
        </div>
        <div class="ctx-sum"><span>{tp('pmn.ctx_of').replace('{a}', num(codeContext().used)).replace('{b}', num(codeContext().total))}</span><b>{codeContext().pct} %</b></div>
      </div>
    </Show>
  )
}

export default function CodeContext() {
  const files = () => contextFiles(chatState.messages, running() ? agentRun().steps : [])
  return (
    <div class="ctx-pane" data-testid="context-pane">
      <ContextUse />
      <Show when={codeContext()}>
        <dl class="ctx-parts">
          <For each={codeContext().parts}>{(p) => <div><dt><i class={`ctx-p-${p.key}`} />{t('ctx.layer.' + p.key)}</dt><dd>{num(p.tokens)}</dd></div>}</For>
          <Show when={codeContext().reserve}><div><dt><i class="ctx-p-reserve" />{tp('pmn.ctx_reserve')}</dt><dd>{num(codeContext().reserve)}</dd></div></Show>
          <div><dt><i class="ctx-p-free" />{tp('pmn.ctx_free')}</dt><dd>{num(codeContext().free)}</dd></div>
        </dl>
        <button type="button" class="btn btn-glass" data-testid="context-compact" disabled={running() || chatState.isStreaming} onClick={() => setSendRequest('/compact')}>{tp('pmn.ctx_compact')}</button>
      </Show>
      <Show when={files().length}>
        <h3>{tp('pmn.ctx_files')}</h3>
        <ul class="ctx-files"><For each={files()}>{(f) => <li title={displayPath(f.path)}><Icon name={f.changed ? 'pencil' : 'file'} size={14} /><span>{displayPath(f.path)}</span></li>}</For></ul>
      </Show>
    </div>
  )
}
