/**
 * ActivityCard.jsx — Tercer nivel de la actividad del agente: la tarjeta de un paso. Para un comando, con qué se ejecutó, el comando, su
 * salida y cómo terminó; para el resto, la entrada real (diff, contenido, consulta) y su resultado. También las miniaturas de las imágenes.
 */
import { For, Show, createSignal } from 'solid-js'
import Icon from './Icon'
import { t, lang } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { chatInput, clip, highlight } from '../services/stepgroups.js'
import { terminalName, commandOutput, sandboxName, stepOk, spell, imageUrl } from '../services/stepActivity.js'

/** Despliegue por altura sin medir: el contenido se monta la primera vez que se abre. */
export function Fold(props) {
  const [seen, setSeen] = createSignal(false)
  const open = () => { if (props.open) setSeen(true); return !!props.open }
  return (
    <div class="act-fold" classList={{ open: open() }} inert={!open()}>
      <div><Show when={seen()}>{props.children}</Show></div>
    </div>
  )
}

export const Chevron = (p) => (
  <svg class="act-chev" classList={{ open: p.open }} width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
)

/** Miniaturas de las imágenes creadas o vistas. Pulsar una la amplía ahí mismo. Si ya no existe, queda su nombre. */
export function Thumbs(props) {
  const [big, setBig] = createSignal(null)
  return (
    <div class="act-imgs" data-testid="activity-images">
      <For each={props.paths}>{(path) => {
        const [gone, setGone] = createSignal(false)
        const name = path.split('/').pop()
        return (
          <button type="button" class="act-img" classList={{ big: big() === path }} title={path} aria-expanded={big() === path}
            aria-label={`${tp('pmn.act_zoom')}: ${name}`} disabled={gone()} onClick={() => setBig(big() === path ? null : path)}>
            <Show when={!gone()} fallback={<span class="act-img-gone"><Icon name="image" size={16} />{name}</span>}>
              <img src={imageUrl(path, props.media)} alt={name} loading="lazy" onError={() => setGone(true)} />
            </Show>
          </button>
        )
      }}</For>
    </div>
  )
}

const KIND = { diff: 'pmn.act_k_diff', url: 'pmn.act_k_web', query: 'pmn.act_k_search' }

export default function ActivityCard(props) {
  const s = () => props.s
  const cmd = () => s().name === 'run_command'
  const [more, setMore] = createSignal(false)
  const input = () => chatInput(s())
  const label = () => (cmd() ? terminalName(s().args?.command) : input() ? tp(KIND[input().kind] || (['write_file', 'create_document'].includes(s().name) ? 'pmn.act_k_file' : 'pmn.act_k_input')) : tp('pmn.act_k_result'))
  const full = () => (cmd() ? commandOutput(s()).text : String(s().result ?? ''))
  const out = () => (more() ? { text: full(), cut: false } : clip(full(), cmd() ? 1600 : 600))
  const copyText = () => String(input()?.diff ?? input()?.code ?? '') || full()
  const ok = () => stepOk(s())
  const code = () => (cmd() ? commandOutput(s()).code : null)
  return (
    <div class="act-card ag-detail" data-testid="activity-card" data-kind={cmd() ? 'terminal' : input()?.kind || 'result'}>
      <div class="act-card-h">
        <span data-testid="activity-terminal">{label()}</span>
        <Show when={sandboxName(s())}><small title={tp('pmn.act_sandbox')}>{sandboxName(s())}</small></Show>
        <button type="button" class="ag-copy" onClick={() => navigator.clipboard?.writeText(copyText()).catch(() => {})} aria-label={t('ux.steps.copy')} title={t('ux.steps.copy')}><Icon name="copy" size={13} /></button>
      </div>
      <Show when={s().desc_key}><p class="ag-desc">{t(s().desc_key)}</p></Show>
      <Show when={input()?.untrusted}><span class="ag-untrusted"><Icon name="warning" size={11} /> {t('ag.untrusted')}</span></Show>
      <Show when={input()}>
        <pre class={`ag-input ag-input-${input().kind}`} classList={{ 'act-cmd': cmd() }} data-lang={input().lang || ''}>
          <Show when={cmd()}><i aria-hidden="true">$ </i></Show>
          <For each={highlight(input().diff ?? input().code, input().lang, input().diff != null ? 'diff' : 'code')}>{(tk) =>
            tk.k ? <span class={`hl-${tk.k}`}>{tk.v}</span> : tk.v}</For>
        </pre>
      </Show>
      <Show when={s().ok !== false && full()}>
        <pre class="ag-output">{out().text}</pre>
        <Show when={out().cut}><button type="button" class="ag-more" onClick={() => setMore(true)}>{t('ag.see_more')}</button></Show>
      </Show>
      <Show when={s().ok === false && (s().error || s().result)}><div class="ag-error" role="alert"><Icon name="warning" size={12} /> <span>{s().error || clip(s().result, 300).text}</span></div></Show>
      <div class="act-card-f">
        <Show when={s().ok === false && props.onRetry}><button type="button" class="ag-retry" title={t('ux.steps.retry_hint')} onClick={() => props.onRetry(s())}>{t('ux.steps.retry')}</button></Show>
        <Show when={spell(s().ms, lang())}><span>{spell(s().ms, lang())}</span></Show>
        <Show when={cmd() && s().exec?.timeout}><span>{tp('pmn.act_timeout')}</span></Show>
        <Show when={code()}><span>{tp('pmn.act_exit').replace('{n}', code())}</span></Show>
        <span class="act-verdict" classList={{ bad: !ok() }} data-testid="activity-verdict"><Icon name={ok() ? 'check' : 'close'} size={12} />{tp(ok() ? 'pmn.act_ok' : 'pmn.act_bad')}</span>
      </div>
    </div>
  )
}
