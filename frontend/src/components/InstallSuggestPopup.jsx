// components/InstallSuggestPopup.jsx — 15-dic: ventana emergente con la propuesta del orquestador de activar/instalar un plugin,
// un conector MCP o una skill «/nombre». Solo actúa al pulsar; «Ahora no» y «No volver a sugerir» se recuerdan (solo el id).
import { attachPanel } from '../services/panel16.js'
import { Show, createSignal, createEffect, onCleanup } from 'solid-js'
import axios from 'axios'
import { tp } from '../services/pmnText.js'
import { t } from '../stores/i18n.js'
import { installSuggestion, setInstallSuggestion, accept, answer, whyText } from '../services/installSuggest.js'

const post = (u, b) => axios.post(u, b).then(r => r.data).catch(e => e?.response?.data || null)

export default function InstallSuggestPopup(props) {
  const [busy, setBusy] = createSignal(false)
  const [msg, setMsg] = createSignal('')
  const cur = () => installSuggestion()
  const s = () => cur()?.s
  const opts = () => ({ conv: cur()?.conv || 'chat', incognito: !!cur()?.incognito })
  // 16-dic: si la tarjeta salió ANTES de empezar la tarea (preflight), la tarea espera a esta decisión
  let panel, timer, resolved, previous
  const [collapsed,setCollapsed]=createSignal(false)
  const [accepted,setAccepted]=createSignal(false)
  const done = (choice) => {
    if (resolved===cur()) return
    resolved=cur()
    resolved?.onDone?.(choice)
  }
  const close = (choice) => {
    if (!s() || busy()) return
    if (!accepted()) answer(s(), choice, post, opts())
    const restore=panel?.contains(document.activeElement)
    const card=cur()
    done(choice)
    if (cur()===card) setInstallSuggestion(null)
    if (restore) previous?.focus({preventScroll:true})
  }
  createEffect(() => {
    const card=cur()
    clearTimeout(timer)
    setCollapsed(false)
    setAccepted(false)
    setMsg('')
    if (card) previous=document.activeElement
  })
  createEffect(() => {
    if (!cur() || collapsed()) return
    onCleanup(attachPanel(null,panel,() => {
      if (busy()) return
      if (accepted()) return close('later')
      const restore=panel.contains(document.activeElement)
      setCollapsed(true)
      if (restore) previous?.focus({preventScroll:true})
    }, {fixed:true}))
  })
  onCleanup(() => clearTimeout(timer))
  const go = async () => {
    const card = cur()
    setBusy(true)
    try {
      const r = await accept(s(), post, { onUseSkill: props.onUseSkill })
      if (cur() !== card) return
      answer(s(), 'accept', post, opts())
      done(r.ok ? 'accept' : 'later')
      setMsg(tp(r.key) + (r.detail ? `: ${r.detail}` : ''))
      setAccepted(!!r.ok)
      if (r.ok) timer=setTimeout(() => { if (cur() === card) { setInstallSuggestion(null); setMsg('') } }, 2500)
    } finally { setBusy(false) }
  }
  // UI7-ISG: tarjeta sobria como «Your installed plugins» de Claude: cabecera con icono y cierre, una fila con el elemento sugerido
  // (icono, nombre, tipo · descripción, por qué) y la acción a la derecha; «Ahora no» y «No volver a sugerir» discretos al pie.
  const kindKey = () => 'ui7.isg_kind_' + (s()?.kind || 'plugin')
  return (
    <Show when={s()}>
      <Show when={collapsed()}>
        <button class="isg-pop isg7" onClick={()=>setCollapsed(false)}>{tp('pmn.isg_title_' + s().kind).replace('{x}', s().name)}</button>
      </Show>
      <div ref={panel} hidden={collapsed()} class="isg-pop isg7" role="dialog" aria-labelledby="isg-title" data-testid="install-suggest" data-attention="pending">
        <div class="isg7-head">
          <span class="isg7-hico" aria-hidden="true"><PlugIco /></span>
          <span class="isg7-htitle">{tp('pmn.isg_title_' + s().kind).replace('{x}', s().name)}</span>
          <button class="isg7-x" disabled={busy()} aria-label={tp('pmn.isg_later')} title={tp('pmn.isg_later')} onClick={() => close('later')}>
            <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3.5l9 9M12.5 3.5l-9 9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
          </button>
        </div>
        <div class="isg7-row">
          <span class="isg7-ico" aria-hidden="true"><Show when={s().kind === 'skill'} fallback={<PlugIco />}><SkillIco /></Show></span>
          <div class="isg7-body">
            <div class="isg7-name" id="isg-title">{s().kind === 'skill' ? '/' + s().name : s().name}</div>
            <div class="isg7-desc">{t(kindKey())}<Show when={s().description}> · {s().description}</Show></div>
            <Show when={whyText(s(), tp)}><div class="isg7-why">{tp('pmn.isg_why')} {whyText(s(), tp)}</div></Show>
            <Show when={s().kind === 'mcp'}>
              <ul class="isg-facts isg7-facts">
                <li>{tp('pmn.isg_mcp_disabled')}</li>
                <Show when={s().domains.length}><li>{tp('pmn.isg_mcp_net').replace('{x}', s().domains.join(', '))}</li></Show>
                <Show when={s().needs_keys.length}><li>{tp('pmn.isg_mcp_keys').replace('{x}', s().needs_keys.join(', '))}</li></Show>
                <Show when={s().warning}><li>{tp('pmn.isg_mcp_license')}</li></Show>
              </ul>
            </Show>
            <Show when={msg()}><div class="isg-msg isg7-msg" role="status">{msg()}</div></Show>
          </div>
          <button class="isg7-cta" disabled={busy() || accepted()} data-testid="install-suggest-accept" onClick={go}>{tp('pmn.isg_do_' + s().action)}</button>
        </div>
        <div class="isg7-foot">
          <button class="isg7-link" disabled={busy()} onClick={() => close('later')}>{tp('pmn.isg_later')}</button>
          <button class="isg7-link" disabled={busy()} onClick={() => close('never')}>{tp('pmn.isg_never')}</button>
        </div>
      </div>
    </Show>
  )
}

const PlugIco = () => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-10 0z" /><path d="M12 16v5" /></svg>
const SkillIco = () => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" /></svg>
