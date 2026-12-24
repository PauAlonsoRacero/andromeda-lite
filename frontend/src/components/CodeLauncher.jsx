/**
 * CodeLauncher.jsx — Resumen del panel derecho de Code, lo primero que se ve al desplegarlo: los hilos de la carpeta, el contexto de la
 * conversación y la lista de paneles, con nombre. Es el único sitio donde se ofrecen todos.
 */
import { For, Show } from 'solid-js'
import Icon from './Icon.jsx'
import { ContextUse } from './CodeContext.jsx'
import { PANE_ICON, addablePanes } from '../services/codeLayout.js'
import { stateKey } from '../services/threads.js'
import { revealThread, startThread, threadRows } from '../stores/codeThreads.js'
import { t } from '../stores/i18n.js'
import { paneLabel } from '../services/paneLabel.js'
import { tp } from '../services/pmnText.js'
import '../styles/threads.css'

const SECTIONS = ['threads', 'context']
const SHOWN = 4

export default function CodeLauncher(props) {
  const open = () => threadRows().filter(r => !r.resolved)
  const Head = (p) => (
    <div class="code-sec-h">
      <button type="button" data-pane={p.pane} data-testid={`code-launch-${p.pane}`} onClick={() => props.onPick(p.pane)}>
        <span>{p.children}</span><Show when={p.count}><small>{p.count}</small></Show><Icon name="chevron" size={12} />
      </button>
      {p.action}
    </div>
  )
  return (
    <div class="code-launch">
      <Show when={props.folderId}>
        <section aria-label={t('ux.code.tab_threads')} data-testid="code-sec-threads">
          <Head pane="threads" count={open().length} action={<Show when={!props.incognito?.()}>
            <button type="button" class="ui-icon-btn sm" data-testid="code-sec-new-thread" title={tp('thr.new')} aria-label={tp('thr.new')} onClick={startThread}><Icon name="plus" size={14} /></button></Show>}>{t('ux.code.tab_threads')}</Head>
          <Show when={open().length} fallback={<p class="ctx-none">{tp('pmn.thr_none')}</p>}>
            <For each={open().slice(0, SHOWN)}>{(r) => (
              <button type="button" class="code-sec-row" onClick={() => revealThread(r.id)} title={`${r.title} · ${tp(stateKey(r.state))}`}>
                <span class="thr-state" data-state={r.state} role="img" aria-label={tp(stateKey(r.state))} /><span>{r.title}</span><Show when={r.unread}><i class="thr-dot" role="img" aria-label={tp('thr.unread')} /></Show>
              </button>
            )}</For>
          </Show>
        </section>
      </Show>
      <section aria-label={t('ctx.title')} data-testid="code-sec-context">
        <Head pane="context">{t('ctx.title')}</Head>
        <ContextUse />
      </section>
      <nav aria-label={t('ux.code.panels')}>
        <h2>{t('ux.code.panels')}</h2>
        <For each={addablePanes([], props.folderId).filter(k => !SECTIONS.includes(k))}>{(k) => (
          <button type="button" data-pane={k} data-testid={`code-launch-${k}`} onClick={() => props.onPick(k)}>
            <Icon name={PANE_ICON[k]} size={16} /><span>{paneLabel(k)}</span><Show when={k === 'changes' && props.changes}><i class="code-badge">{props.changes}</i></Show>
          </button>
        )}</For>
      </nav>
    </div>
  )
}
