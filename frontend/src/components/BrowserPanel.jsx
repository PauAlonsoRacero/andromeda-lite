/** Navegación en pestañas. Lectura pública y vista interactiva de desarrollo. */
import { For, Show, createSignal, createEffect, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import '../styles/environments.css'
import { t } from '../stores/i18n.js'
import { pollWhileVisible } from '../services/poll.js'
import { openExternal } from '../services/openurl.js'
import { VIEWPORTS, VIEWPORTS_UI, normalizeUrl, isLocalDev, reasonKey, histPush, histMove, canMove, localServers, frameNotice } from '../services/browserview.js'
import { listUrl, tailUrl, sinAnsi } from '../services/bgprocs.js'
import { usableFolderId } from '../stores/codeFolders.js'
import Icon from './Icon.jsx'
import HandoffBar from './HandoffBar.jsx'          // NEW-15: cesión del navegador del agente
import DelegatedSites from './DelegatedSites.jsx'  // NEW-38: perfil dedicado por sitio

const JSON_HDR = { 'Content-Type': 'application/json' }
const NOTICE = { external: 'pane.br_ext_note', frame_denied: 'pane.br_denied', down: 'pane.br_down' }
const VP_KEY = { fit: 'pane.br_vp_fit', mobile: 'pane.br_vp_mobile', tablet: 'pane.br_vp_tablet', desktop: 'ui.desktop' }

export default function BrowserPanel() {
  const [tabs, setTabs] = createSignal([1])
  const [selected, select] = createSignal(1)
  const [labels, setLabels] = createSignal({})
  const [tools, setTools] = createSignal(false)
  let next = 1
  const add = () => { setTabs(a => [...a, ++next]); select(next) }
  const close = id => {
    const i = tabs().indexOf(id)
    const rest = tabs().filter(k => k !== id)
    setTabs(rest)
    setLabels(prev => Object.fromEntries(Object.entries(prev).filter(([k]) => Number(k)!==id)))
    if (!rest.length) add()
    else if (selected() === id) select(rest[Math.min(i,rest.length-1)])
  }
  const [policy, setPolicy] = createSignal({ profile: { sandbox: 'allow-scripts allow-forms' }, approved: [] })
  const [procs, setProcs] = createSignal([])
  const loadPolicy = async () => { try { const r = await fetch('/api/browser/policy'); if (r.ok) setPolicy(await r.json()) } catch { /* sin backend */ } }
  async function loadProcs() {
    try { setProcs((await axios.get(listUrl(usableFolderId()))).data.processes || []) } catch { setProcs([]) }
  }
  onMount(() => { loadPolicy(); loadProcs(); onCleanup(pollWhileVisible(loadProcs, 5000)) })
  const servers = () => localServers(procs())

  return <div class="br-panel br-work">
    <div class="br-strip">
      <div class="env-tabs" role="tablist" aria-label={t('pane.tab_browser')}>
        <For each={tabs()}>{id => <div class="env-tab" classList={{on:selected()===id}}>
          <button type="button" class="br-name" role="tab" tabindex={selected()===id ? 0 : -1} aria-selected={selected()===id} onClick={() => select(id)}>
            <Icon name="globe" size={14}/><span>{labels()[id] || t('desk.tab')}</span>
          </button>
          <button class="env-tab-x" aria-label={t('uic.close')} onClick={() => close(id)}>×</button>
        </div>}</For>
        <button class="env-ib" disabled={tabs().length>=8} aria-label={t('desk.tab')} onClick={add}><Icon name="plus" size={16}/></button>
      </div>
      <button class="env-ib" aria-expanded={tools()} aria-label={t('pane.term_menu')} onClick={()=>setTools(v=>!v)}><Icon name="more" size={16}/></button>
    </div>
    <Show when={tools()}><HandoffBar/><DelegatedSites/></Show>
    <For each={tabs()}>{id => <BrowserTab active={id===selected()} options={tools()} policy={policy} servers={servers} procs={procs} loadPolicy={loadPolicy}
      label={v=>setLabels(prev=>({...prev,[id]:v}))}/>}</For>
  </div>
}

function BrowserTab(props) {
  const {policy,servers,procs,loadPolicy} = props
  let address, pending
  const [reading,setReading] = createSignal(null)
  const [busy,setBusy] = createSignal(false)
  const [scale,setScale] = createSignal(16)
  createEffect(()=>{ if(props.active) queueMicrotask(()=>{ address?.focus(); address?.select() }) })
  onCleanup(()=>pending?.abort())
  const [input, setInput] = createSignal('')
  const [hist, setHist] = createSignal({ list: [], i: -1 })
  const [shown, setShown] = createSignal('')             // lo que está en el iframe ('' = nada)
  const [reload, setReload] = createSignal(0)
  const [blocked, setBlocked] = createSignal(null)       // {reason, href}
  const [notice, setNotice] = createSignal(null)         // {kind: external|frame_denied|down, href}
  const [view, setView] = createSignal('fit')
  const [copied, setCopied] = createSignal(false)
  const [console_, setConsole] = createSignal(null)      // salida del proceso que sirve el puerto actual
  const current = () => hist().list[hist().i] || ''

  async function show(href) {
    pending?.abort()
    pending = new AbortController()
    const {signal} = pending
    const post = path => fetch('/api/browser/'+path, {method:'POST', headers:JSON_HDR, body:JSON.stringify({url:href}), signal})
    setBusy(true); setReading(null); setShown(''); setBlocked(null); setNotice(null); setConsole(null)
    props.label(new URL(href).host)
    try {
      const r = await (await post('check')).json()
      if (signal.aborted) return
      if (!r.allowed) { setBlocked({reason:r.reason,href}); return }
      const n = frameNotice(r)
      if (n === 'external') {
        const response = await post('read')
        const doc = await response.json()
        if (signal.aborted) return
        if (response.ok && doc.text) { setReading(doc); if(doc.title) props.label(doc.title); return }
      }
      if (n) { setNotice({kind:n,href}); return }
      setShown(href); setReload(x=>x+1)
    } catch { if(!signal.aborted) setNotice({kind:'down',href}) }
    finally { if(!signal.aborted) setBusy(false) }
  }
  async function go(raw = input()) {
    const href = normalizeUrl(raw)
    if (!href) { pending?.abort(); setBusy(false); setShown(''); setNotice(null); setReading(null); setBlocked({ reason: 'url_invalid', href: '' }); return }
    setInput(href); setHist(h => histPush(h, href)); await show(href)
  }
  async function move(d) {
    if (!canMove(hist(), d)) return
    setHist(h => histMove(h, d)); setInput(current()); await show(current())
  }
  const refresh = () => (shown() ? setReload(n => n + 1) : current() && show(current()))
  async function approve() {
    const href = blocked()?.href
    if (!href) return
    const r = await fetch('/api/browser/approve', { method: 'POST', headers: JSON_HDR, body: JSON.stringify({ url: href }) })
    await loadPolicy()
    if (r.ok && current()===href) show(href)
  }
  createEffect(()=>{ if(shown() && !policy().approved.includes(new URL(shown()).host.replaceAll('[','').replaceAll(']',''))) setShown('') })
  async function revoke(u) {
    await fetch('/api/browser/approve', { method: 'DELETE', headers: JSON_HDR, body: JSON.stringify({ url: 'http://' + u.replace(/^::1:/,'[::1]:') }) })
    await loadPolicy()
  }
  async function toggleConsole() {
    if (console_()) { setConsole(null); return }
    let port = ''
    try { port = new URL(current()).port } catch { /* */ }
    const p = procs().find(x => x.alive && String(x.port) === port)
    if (!p) { setConsole({ text: t('code.bg.no_output') }); return }
    try { setConsole({ text: sinAnsi((await axios.get(tailUrl(p.id))).data.output) || t('code.bg.no_output'), cmd: p.command }) } catch { setConsole({ text: t('code.bg.no_output') }) }
  }
  const copy = async () => { try { await navigator.clipboard.writeText(current() || input()); setCopied(true); setTimeout(() => setCopied(false), 1500) } catch { /* sin portapapeles */ } }
  const frameStyle = () => { const v = VIEWPORTS[view()]; return v ? { width: v.w + 'px', height: v.h + 'px', 'max-width': view() === 'desktop' ? 'none' : '100%' } : { width: '100%', height: '100%' } }
  const canApprove = () => blocked()?.reason === 'private_network' && isLocalDev(blocked().href)

  return (
    <div class="br-panel" style={{display:props.active?'flex':'none'}}>
      <form class="env-bar" role="toolbar" aria-label={t('pane.tab_browser')} onSubmit={(e) => { e.preventDefault(); go() }}>
        <button class="env-ib" type="button" aria-label={t('imp.back')} title={t('imp.back')} disabled={!canMove(hist(), -1)} onClick={() => move(-1)}><Icon name="undo" size={14} /></button>
        <button class="env-ib" type="button" aria-label={t('ui.fwd')} title={t('ui.fwd')} disabled={!canMove(hist(), 1)} onClick={() => move(1)}><Icon name="redo" size={14} /></button>
        <button class="env-ib" type="button" aria-label={t('pane.br_reload')} title={t('pane.br_reload')} disabled={!current()} onClick={refresh}><Icon name="refresh" size={14} /></button>
        <input ref={address} type="text" class="env-url" value={input()} onInput={(e) => setInput(e.currentTarget.value)} placeholder={t('pane.br_ph')} aria-label={t('pane.br_ph')} spellcheck={false}
          autocapitalize="off" autocorrect="off" />
        <Show when={props.options}><select class="env-sel" value={view()} onChange={(e) => setView(e.currentTarget.value)} aria-label={t('pane.br_viewport')} title={t('pane.br_viewport')}>
          <For each={VIEWPORTS_UI}>{(k) => <option value={k}>{t(VP_KEY[k])}</option>}</For>
        </select>
        <button class="env-ib" type="button" aria-label={t('code.bg.output')} title={t('code.bg.output')} aria-pressed={!!console_()} disabled={!shown()} onClick={toggleConsole}><Icon name="terminal" size={14} /></button>
        <button class="env-ib" type="button" aria-label={copied() ? t('pane.br_copied') : t('pane.br_copy')} title={copied() ? t('pane.br_copied') : t('pane.br_copy')} disabled={!current() && !input()} onClick={copy}><Icon name={copied() ? 'check' : 'copy'} size={14} /></button>
        <button class="env-ib" type="button" aria-label={t('pane.br_external')} title={t('pane.br_external')} disabled={!current()} onClick={() => openExternal(current())}><Icon name="share" size={14} /></button>
        </Show>
        <button class="env-ib" type="submit" aria-label={t('pane.tab_browser')}>→</button>
      </form>
      <Show when={busy()}><div class="br-loading" role="progressbar" aria-label={t('pane.tab_browser')}/></Show>
      <Show when={servers().length || policy().approved.length}>
        <div class="env-chips" aria-label={t('pane.br_detected')}>
          <For each={servers()}>{(s) => (
            <button class="env-chip on" title={s.command} onClick={() => { setInput(s.url); go(s.url) }}><Icon name="globe" size={11} />localhost:{s.port}</button>
          )}</For>
          <For each={policy().approved}>{(u) => (
            <span class="env-chip">{u}<button aria-label={t('pane.br_revoke')} title={t('pane.br_revoke')} onClick={() => revoke(u)}><Icon name="close" size={9} /></button></span>
          )}</For>
        </div>
      </Show>
      <Show when={blocked()}>
        <div class="env-note warn" role="alert"><Icon name="warning" size={13} />{t(reasonKey(blocked().reason))}
          <Show when={canApprove()}><button class="btn btn-glass" onClick={approve}>{t('pane.br_approve')}</button></Show>
        </div>
      </Show>
      <Show when={reading()}>{doc => <div class="br-read">
        <div class="br-readbar"><span>{t('desk.reader')}</span>
          <button aria-label={t('uic.zoom_out')} disabled={scale()<=12} onClick={()=>setScale(n=>n-2)}>A−</button>
          <button aria-label={t('uic.zoom_in')} disabled={scale()>=24} onClick={()=>setScale(n=>n+2)}>A+</button>
          <button onClick={()=>openExternal(current())}>{t('pane.br_external')} ↗</button>
        </div>
        <article style={{'font-size':scale()+'px'}}>
          <h2>{doc().title || current()}</h2>
          <div>{doc().text}{doc().truncated ? '…':''}</div>
          <For each={doc().links}>{link=><button title={link.url} onClick={()=>go(link.url)}>{link.label} →</button>}</For>
        </article>
      </div>}</Show>
      <Show when={!reading() && !busy()}><div class="br-stage" classList={{ device: view() !== 'fit' }}>
        <Show when={shown()} fallback={
          <Show when={notice()} fallback={
            <div class="env-empty"><Icon name="globe" size={29} /><b>{t("pane.tab_browser")}</b><span>{t('pane.br_empty')}</span>
              <Show when={servers().length}><div class="env-acts"><For each={servers()}>{(s) => <button class="btn btn-glass" onClick={() => go(s.url)}>localhost:{s.port}</button>}</For></div></Show>
            </div>}>
            <div class="env-empty" role="status" data-testid="br-notice">
              <Icon name={notice().kind === 'down' ? 'warning' : 'globe'} size={26} />
              <b>{notice().href}</b>
              <span>{t(notice().kind === 'external' ? 'desk.unavailable' : NOTICE[notice().kind])}</span>
              <div class="env-acts">
                <Show when={notice().kind === 'down'}><button class="btn btn-glass" onClick={() => show(notice().href)}>{t('err.retry')}</button></Show>
                <button class="btn btn-glass" onClick={() => openExternal(notice().href)}><Icon name="share" size={13} />{t('pane.br_external')}</button>
                <button class="btn btn-ghost" onClick={copy}>{copied() ? t('pane.br_copied') : t('pane.br_copy')}</button>
              </div>
            </div>
          </Show>
        }>
          <For each={[reload()]}>{() => (
            <iframe class="br-frame" style={frameStyle()} src={shown()} title={t('pane.tab_browser')} sandbox={policy().profile.sandbox} referrerpolicy="no-referrer" allow="" />
          )}</For>
        </Show>
      </div>
      </Show><Show when={console_()}>
        <pre class="env-out" aria-live="polite" aria-label={t('code.bg.output')}><Show when={console_().cmd}><b>$ {console_().cmd}{'\n'}</b></Show>{console_().text}</pre>
      </Show>
      <Show when={props.options}><div class="env-foot">{t('pane.br_note')}</div></Show>
    </div>
  )
}
