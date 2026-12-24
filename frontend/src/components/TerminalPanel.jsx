/**
 * TerminalPanel.jsx — PANE-02 + UI-B: terminal interactivo real (xterm.js sobre un pty del backend) en la carpeta de la sesión.
 * - Sin token en la URL: el primer mensaje del socket es {type:"auth",token,id}.
 * - Varias pestañas (+), cada una una terminal viva en el servidor; al recargar se reanuda por id (el servidor reenvía el búfer).
 * - Reconexión automática con espera creciente (termprefs.reconnectDelay) y botón «Reconectar» si se agota.
 * - Barra: buscar (con anterior/siguiente), copiar, pegar, limpiar, detener (mata la terminal y sus procesos), ajustes.
 * - Tema desde los tokens CSS (termprefs.termTheme). WKWebView: sin window.confirm (confirmación en línea) y pegar con
 *   navigator.clipboard solo si existe; si no, el foco vuelve a la terminal y ⌘V pega (xterm escucha el evento paste nativo).
 * - Carpeta inexistente o sin carpeta: CodeFolderNotice (elegir otra) en vez de fallar.
 */
import { For, Show, createSignal, createMemo, onCleanup, onMount, createEffect, on } from 'solid-js'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import { SearchAddon } from '@xterm/addon-search'
import '@xterm/xterm/css/xterm.css'
import '../styles/environments.css'
import { sessionToken } from '../services/session.js'
import { usableFolderId } from '../stores/codeFolders.js'
import { t } from '../stores/i18n.js'
import { openExternal } from '../services/openurl.js'
import { errorMessage } from '../services/errors.js'
import { pickTerminalPrefs, TERM_DEFAULTS, reconnectDelay, termTheme } from '../services/termprefs.js'
import Icon from './Icon.jsx'
import CodeFolderNotice from './CodeFolderNotice.jsx'

const JSON_HDR = { 'Content-Type': 'application/json' }
const wsUrl = () => `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/code/terminal/ws`
const PREFS_KEY = 'andromeda_term_prefs'
const loadPrefs = () => { try { return pickTerminalPrefs(JSON.parse(localStorage.getItem(PREFS_KEY) || 'null')) } catch { return { ...TERM_DEFAULTS } } }
const cssVar = (k) => getComputedStyle(document.documentElement).getPropertyValue(k)
// La respuesta de error puede venir plana ({error_key}) o como detalle de HTTPException ({detail:{error_key}}).
const fetchErr = (r, d) => errorMessage({ response: { status: r.status, data: d } }, 'pane.term_fail')

function TermView(props) {
  let host
  let term, fit, search, ws, ro, retryTimer
  let tries = 0, resizeFrame, watchdog
  let closed = false
  const [state, setState] = createSignal('connecting')   // connecting | open | exited | error

  function connect() {
    clearTimeout(retryTimer)
    ws = new WebSocket(wsUrl())
    clearTimeout(watchdog)
    watchdog = setTimeout(() => ws?.close(), 12000)
    ws.binaryType = 'arraybuffer'
    ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token: sessionToken || '', id: props.id }))
    ws.onmessage = (ev) => {
      if (typeof ev.data !== 'string') { term.write(new Uint8Array(ev.data)); return }
      let m; try { m = JSON.parse(ev.data) } catch { return }
      if (m.type === 'ready') { clearTimeout(watchdog); tries = 0; setState('open'); sendSize()
        if (props.active() && !document.activeElement?.matches('input')) term.focus() }
      else if (m.type === 'exit') { setState('exited'); props.onExit?.(m.code) }
    }
    ws.onclose = () => {
      clearTimeout(watchdog)
      if (closed || state() === 'exited') return
      const d = reconnectDelay(tries++)                     // reconexión automática: 0,5 s, 1 s, 2 s… y luego botón
      if (d == null) { setState('error'); return }
      setState('connecting'); retryTimer = setTimeout(connect, d)
    }
  }
  createEffect(()=>{const z=props.zoom; if(term && z!==term.options.fontSize) {term.options.fontSize=z;fit.fit()} })
  const sendSize = () => { if (ws?.readyState === 1 && term) ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows })) }
  const send = (data) => { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: 'input', data })) }

  onMount(() => {
    const p = props.prefs()
    term = new Terminal({
      cursorBlink: p.blink, cursorStyle: p.cursor, scrollback: p.scrollback, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
      fontSize: props.zoom, lineHeight: 1.15, allowTransparency:true, allowProposedApi: false, convertEol: false, macOptionIsMeta: true, theme: {...termTheme(cssVar),background:'#00000000'},
    })
    fit = new FitAddon(); search = new SearchAddon()
    term.loadAddon(fit); term.loadAddon(search)
    term.loadAddon(new WebLinksAddon((_e, url) => { openExternal(url) }))
    term.open(host); try { fit.fit() } catch { /* aún sin tamaño */ }
    term.onData(send)
    term.onSelectionChange(() => { if (props.prefs().copyOnSelect && term.hasSelection()) navigator.clipboard?.writeText(term.getSelection()).catch(() => {}) })
    term.onResize(sendSize)
    ro = new ResizeObserver(() => {
      if (!props.active() || resizeFrame) return
      resizeFrame = requestAnimationFrame(() => { resizeFrame = 0; if (!closed && host.clientWidth) fit.fit() })
    })
    ro.observe(host)
    props.register?.({
      focus: () => term.focus(),
      find: (q, back) => (back ? search.findPrevious(q) : search.findNext(q)),
      clear: () => { term.clear(); term.focus() },
      copy: async () => { const s = term.getSelection(); if (s) { try { await navigator.clipboard.writeText(s) } catch { /* sin permiso */ } } term.focus() },
      paste: async () => {
        try { const s = await navigator.clipboard.readText(); if (s) term.paste(s) } catch { /* WKWebView puede negarlo: ⌘V sigue funcionando */ }
        term.focus()
      },
    })
    connect()
  })
  createEffect(() => { const p = props.prefs(); if (!term) return; term.options.cursorStyle = p.cursor; term.options.cursorBlink = p.blink; term.options.scrollback = p.scrollback })
  // no le quita el foco a la pestaña que se está renombrando
  createEffect(() => { if (props.active() && term) { requestAnimationFrame(() => { try { fit.fit(); if (!document.activeElement?.classList?.contains('term-rename')) term.focus() } catch { /* */ } }) } })
  onCleanup(() => { closed = true; clearTimeout(watchdog); cancelAnimationFrame(resizeFrame); props.register?.(null); clearTimeout(retryTimer); ro?.disconnect(); try { ws?.close() } catch { /* */ } term?.dispose() })

  return (
    <div class="term-view" classList={{ 'term-hidden': !props.active() }} data-state={state()}>
      <div class="term-host" ref={host} data-term-id={props.id} />
      <Show when={state() === 'exited'}>
        <div class="env-note" role="status"><Icon name="info" size={13} />{t('pane.term_exited')}
          <button class="btn btn-glass" onClick={() => props.onRestart?.()}>{t('pane.term_new')}</button></div>
      </Show>
      <Show when={state() === 'error'}>
        <div class="env-note warn" role="alert"><Icon name="warning" size={13} />{t('pane.term_lost')}
          <button class="btn btn-glass" onClick={() => { tries = 0; setState('connecting'); connect() }}>{t('pane.term_reconnect')}</button></div>
      </Show>
    </div>
  )
}

export default function TerminalPanel(props) {
  const [list, setList] = createSignal([])
  const [active, setActive] = createSignal('')
  const [info, setInfo] = createSignal({ supported: true, reason: '', sandbox: 'none', sandbox_detail: '', max: 8 })
  const [err, setErr] = createSignal('')
  const [menu, setMenu] = createSignal(false)
  const [finding, setFinding] = createSignal(false)
  const [prefs, setPrefsSig] = createSignal(loadPrefs())
  const [renaming, setRenaming] = createSignal('')
  const [q, setQ] = createSignal('')
  const [confirmId, setConfirmId] = createSignal('')
  const handles = {}
  const ids = createMemo(() => list().map(x => x.id))      // las pestañas se indexan por id: renombrar no remonta el xterm
  const byId = (id) => list().find(x => x.id === id)
  const savePrefs = (patch) => { const n = pickTerminalPrefs({ ...prefs(), ...patch }); setPrefsSig(n); try { localStorage.setItem(PREFS_KEY, JSON.stringify(n)) } catch { /* */ } }
  const folder = () => usableFolderId()
  const h = () => handles[active()]

  let epoch = 0
  const [loading,setLoading] = createSignal(false)
  const [zoom,setZoom] = createSignal(13)
  onCleanup(()=>{epoch++})

  async function refresh() {
    const rev = ++epoch, fid = folder()
    setList([]); setActive(''); setErr(''); setConfirmId(''); setRenaming(''); setLoading(!!fid)
    if (!fid) return
    try {
      const r = await fetch('/api/code/terminals?folder='+encodeURIComponent(fid))
      if (!r.ok) throw new Error()
      const d = await r.json()
      if (rev !== epoch) return
      setInfo(d)
      const live = d.terminals.filter(x => x.alive)
      setList(live)
      setActive(live.find(x=>x.id===props.initial)?.id || live[0]?.id || '')
      setLoading(false)
      if (!live.length && d.supported) await add()
    } catch { if(rev===epoch) setErr(t('pane.term_fail')) }
    finally { if(rev===epoch) setLoading(false) }
  }
  async function add() {
    if (!folder() || loading() || list().length >= info().max) return
    const rev = epoch
    setLoading(true); setErr('')
    try {
      const r = await fetch('/api/code/terminals', { method:'POST', headers:JSON_HDR, body:JSON.stringify({ folder:folder(), isolated:true }) })
      const d = await r.json()
      if(rev!==epoch) return
      if(!r.ok) { setErr(fetchErr(r,d)); return }
      setList(l=>[...l,d]); setActive(d.id)
    } catch { if(rev===epoch) setErr(t('pane.term_fail')) }
    finally { if(rev===epoch) setLoading(false) }
  }
  async function close(id, force = false) {
    if (!id) return false
    const rev = epoch
    const r = await fetch(`/api/code/terminals/${id}${force ? '?force=true' : ''}`, { method: 'DELETE' }).catch(() => null)
    if(rev!==epoch) return false
    if (r?.status === 409 && !force) { setConfirmId(id); return }    // sin window.confirm: WKWebView no siempre lo muestra
    if (!r?.ok && r?.status!==404) { setErr(t('pane.term_lost')); return false }
    setConfirmId('')
    setList(l => l.filter(x => x.id !== id)); if (active() === id) setActive(list()[0]?.id || '')
    return true
  }
  async function rename(id, title) {
    setRenaming('')
    if (!title.trim()) return
    const r = await fetch(`/api/code/terminals/${id}`, { method: 'PATCH', headers: JSON_HDR, body: JSON.stringify({ title }) })
    if (r.ok) { const d = await r.json(); setList(l => l.map(x => x.id === id ? d : x)) }
  }
  // Al cambiar de carpeta (o al elegir una tras el aviso) se listan sus terminales y, si no hay, se abre una
  createEffect(on(folder, refresh))
  function onKey(e) {
    if(e.key==='Escape' && menu()) { e.stopPropagation();setMenu(false);h()?.focus();return }
    const mod = e.metaKey || e.ctrlKey
    if (mod && e.key.toLowerCase() === 'f') { e.preventDefault(); setFinding(true) }
    else if (mod && e.key.toLowerCase() === 'k') { e.preventDefault(); h()?.clear() }
    else if (mod && e.shiftKey && e.key.toLowerCase() === 't') { e.preventDefault(); add() }
  }

  const isolated = () => info().sandbox && info().sandbox !== 'none'
  return (
    <div class="term-panel" onKeyDown={onKey}>
      <Show when={info().supported} fallback={
        <div class="env-empty"><Icon name="terminal" size={22} /><span>{t(info().reason === 'winpty_missing' ? 'pane.term_needs_winpty' : 'pane.term_unsupported')}</span></div>}>
        <Show when={folder()} fallback={<CodeFolderNotice />}>
          <div class="env-bar" role="toolbar" aria-label={t('pane.tab_terminal')}>
            <div class="env-tabs" role="tablist" aria-label={t('pane.term_tabs')}>
              <For each={ids()}>{(id) => (
                <div class="env-tab" classList={{ on: active() === id }} role="tab" aria-controls="term-stage" id={`term-stage-tab-${encodeURIComponent(id)}`} tabindex={active() === id ? 0 : -1} aria-selected={active() === id}
                  onClick={() => setActive(id)} onDblClick={() => setRenaming(id)} onKeyDown={(e) => { if (e.key === 'F2') setRenaming(id) }} title={byId(id)?.cwd}>
                  <Icon name="terminal" size={12} />
                  <Show when={renaming() === id} fallback={<span class="env-tab-t">{byId(id)?.title}</span>}>
                    <input class="term-rename" value={byId(id)?.title || ''} ref={(el) => { const f = () => { if (document.activeElement !== el) { el.focus(); el.select() } }; setTimeout(f, 0); setTimeout(f, 80) }} aria-label={t('pane.term_rename')}
                      onBlur={(e) => rename(id, e.currentTarget.value)} onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') setRenaming('') }} />
                  </Show>
                  <button class="env-tab-x" aria-label={`${t('pane.term_close')}: ${byId(id)?.title || ''}`} onClick={(e) => { e.stopPropagation(); close(id) }}><Icon name="close" size={10} /></button>
                </div>
              )}</For>
              <button class="env-ib" aria-label={t('pane.term_new')} title={`${t('pane.term_new')} (⇧⌘T)`} disabled={list().length >= info().max} onClick={add}><Icon name="plus" size={14} /></button>
            </div>
            <span class="env-chip" classList={{ on: isolated() }} title={info().sandbox_detail}>{isolated() ? t('pane.term_isolated') : t('pane.term_normal')}</span>
            <button class="env-ib" aria-label={t('pane.term_find')} title={`${t('pane.term_find')} (⌘F)`} aria-pressed={finding()} onClick={() => setFinding(v => !v)}><Icon name="eye" size={14} /></button>
            <button class="env-ib" aria-label={t('pane.term_menu')} title={t('pane.term_menu')} aria-expanded={menu()} onClick={() => setMenu(v => !v)}><Icon name="more" size={14} /></button>
          </div>
          <Show when={finding()}>
            <div class="env-find" role="search">
              <input type="search" placeholder={t('pane.term_find')} aria-label={t('pane.term_find')} value={q()} ref={(el) => setTimeout(() => el.focus(), 0)}
                onInput={(e) => { setQ(e.currentTarget.value); h()?.find(e.currentTarget.value) }}
                onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') h()?.find(q(), e.shiftKey); if (e.key === 'Escape') { setFinding(false); h()?.focus() } }} />
              <button class="env-ib" aria-label={t('ov.prev')} onClick={() => h()?.find(q(), true)}><Icon name="chevron" size={12} /></button>
              <button class="env-ib" aria-label={t('ov.next')} onClick={() => h()?.find(q(), false)}><Icon name="chevronDown" size={12} /></button>
              <button class="env-ib" aria-label={t('common.close')} onClick={() => { setFinding(false); h()?.focus() }}><Icon name="close" size={12} /></button>
            </div>
          </Show>
          <Show when={menu()}>
            <div class="env-pop" role="dialog" aria-label={t('pane.term_menu')}>
              <div class="env-acts">
            <button class="env-ib" aria-label={t('snd.ev.copy')} title={t('snd.ev.copy')} onClick={() => h()?.copy()}><Icon name="copy" size={14} /></button>
            <button class="env-ib" aria-label={t('ui.paste')} title={`${t('ui.paste')} (⌘V)`} onClick={() => h()?.paste()}><Icon name="note" size={14} /></button>
            <button class="env-ib" aria-label={t('pane.term_clear')} title={`${t('pane.term_clear')} (⌘K)`} onClick={() => h()?.clear()}><Icon name="undo" size={14} /></button>
            <button class="env-ib" aria-label={t('code.bg.stop')} title={t('code.bg.stop')} disabled={!active()} onClick={() => close(active())}><Icon name="stop" size={14} /></button>
              </div>
              <label>{t('pane.term_cursor')}
                <select value={prefs().cursor} onChange={(e) => savePrefs({ cursor: e.currentTarget.value })}>
                  <option value="block">{t('pane.term_cur_block')}</option><option value="bar">{t('pane.term_cur_bar')}</option><option value="underline">{t('pane.term_cur_under')}</option>
                </select></label>
              <div class="env-acts"><button class="env-ib" aria-label={t('uic.zoom_out')} disabled={zoom()<=10} onClick={()=>setZoom(z=>z-1)}>A−</button>
                <button class="env-chip" onClick={()=>setZoom(13)}>{zoom()} px</button><button class="env-ib" aria-label={t('uic.zoom_in')} disabled={zoom()>=24} onClick={()=>setZoom(z=>z+1)}>A+</button></div>
              <label><input type="checkbox" checked={prefs().blink} onChange={(e) => savePrefs({ blink: e.currentTarget.checked })} /> {t('pane.term_blink')}</label>
              <label><input type="checkbox" checked={prefs().copyOnSelect} onChange={(e) => savePrefs({ copyOnSelect: e.currentTarget.checked })} /> {t('pane.term_copysel')}</label>
              <label>{t('pane.term_scrollback')}
                <input type="number" min="500" max="100000" step="500" value={prefs().scrollback} onChange={(e) => savePrefs({ scrollback: Number(e.currentTarget.value) })} /></label>
            </div>
          </Show>
          <Show when={confirmId()}>
            <div class="env-note warn" role="alertdialog" aria-label={t('pane.term_confirm_close')}><Icon name="warning" size={13} />{t('pane.term_confirm_close')}
              <button class="btn btn-glass" onClick={() => close(confirmId(), true)}>{t('pane.term_close')}</button>
              <button class="btn btn-ghost" onClick={() => setConfirmId('')}>{t('pane.term_cancel')}</button>
            </div>
          </Show>
          <Show when={err()}>
            <div class="env-note warn" role="alert"><Icon name="warning" size={13} />{err()}<button class="btn btn-glass" onClick={refresh}>{t('err.retry')}</button></div>
          </Show>
          <div class="term-stage" role="tabpanel" id="term-stage" aria-labelledby={`term-stage-tab-${encodeURIComponent(active())}`}>
            <For each={ids()}>{(id) => <TermView id={id} zoom={zoom()} prefs={prefs} active={() => active() === id} register={(x) => { handles[id] = x }}
              onRestart={async () => { if(await close(id,true)) add() }} />}</For>
            <Show when={!ids().length && !err()}><div class="env-empty"><Show when={loading()} fallback={<button class="btn btn-glass" onClick={add}>{t('pane.term_new')}</button>}><span class="spin" /></Show></div></Show>
          </div>
        </Show>
      </Show>
    </div>
  )
}
