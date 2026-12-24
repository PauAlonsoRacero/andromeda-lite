import { safeHttp } from '../services/openurl.js'
import '../styles/MCPPanel.css'
import './MCPPanel.css'
import { toast } from './Toaster.jsx'
import Dropdown from './Dropdown.jsx'
import BrandIcon from './BrandIcon.jsx'
import ConnectorTile from './ConnectorTile.jsx'
import SettingsFold from './SettingsFold.jsx'
import { ask } from '../services/dialog.js'
import { onCleanup as cleanEvent } from 'solid-js'
import { on as listen, SYSTEM_CHANGED } from '../stores/events.js'
/**
 * MCPPanel.jsx — Gestión de servidores MCP iOS 26.
 * Activar/desactivar servidores, ver herramientas, reconectar.
 */
import { createSignal, createResource, onMount, For, Show, Suspense } from 'solid-js'
import { createStore, reconcile } from 'solid-js/store'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { notifyChange } from '../stores/events.js'
import InfoButton from './InfoButton.jsx'
import McpRemote from './McpRemote.jsx'      // NEW-03/05: tareas remotas e interfaces

export default function MCPPanel() {
  // Almacén con clave: al refrescar, las fichas se actualizan en su sitio en vez de volver a crearse (perdían el desplegado y el desplazamiento)
  const [store, setStore]       = createStore({ servers: [] })
  const servers = () => store.servers
  const [status, setStatus]     = createSignal(null)
  const [loading, setLoading]   = createSignal(true)
  const [busy, setBusy]         = createSignal(null)
  const [reconnecting, setReconnecting] = createSignal(false)
  const [msg, setMsg]           = createSignal(null)

  const [keyDraft, setKeyDraft] = createSignal({})
  const [diag, setDiag]         = createSignal(null)
  const [installing, setInstalling] = createSignal(null)
  const [changes, setChanges] = createSignal({})            // 9.7.3: herramientas nuevas/cambiadas, bloqueadas hasta reaprobar

  async function loadChanges() {
    try { setChanges((await axios.get('/api/mcp/changes')).data.servers || {}) } catch { setChanges({}) }
  }
  async function approveChange(server, tool, fp) {
    try {
      await axios.post('/api/mcp/changes/approve', fp ? { server, tool, fp } : { server, tool })   // V2-MCP-01: huella mostrada
      await loadChanges(); await loadAll({ silent: true }); notifyChange('mcp')
    } catch (e) { setMsg({ kind: 'error', text: errorMessage(e) }) }
  }
  const changeRows = () => Object.entries(changes()).flatMap(([sid, tools]) =>
    Object.entries(tools || {}).map(([name, info]) => ({ sid, name, kind: info.kind, diff: info.diff || '', fp: info.fp || '' })))

  /** Instala un runtime que falta. F47: primero se pide la PROPUESTA, se muestra
   *  el comando literal y solo si el usuario acepta se envía esa misma orden. */
  async function installRuntime(rt) {
    setInstalling(rt)
    try {
      let r = await axios.post(`/api/mcp/install-runtime/${rt}`, {})
      if (r.data.needs_confirmation && r.data.proposed_command) {
        const ok = await ask(
          t('mcp.confirm_install').replace('{cmd}', r.data.proposed_command))
        if (!ok) { setMsg(null); return }
        setMsg({ kind: 'warn', text: t('mcp.installing').replace('{rt}', rt) })
        r = await axios.post(`/api/mcp/install-runtime/${rt}`, { command: r.data.proposed_command })
      }
      if (r.data.installed) { setMsg(null); toast.success(r.data.message) }
      else setMsg({ kind: 'warn', text: r.data.message })
      await loadAll({ silent: true })
      notifyChange('mcp')
    } catch (e) {
      setMsg({ kind: 'error', text: errorMessage(e) })
    } finally {
      setInstalling(null)
    }
  }

  onMount(() => { loadAll(); loadChanges() })

  /** Guarda una clave de API y reintenta la conexión del servidor que la usa. */
  async function saveKey(keyName) {
    const value = (keyDraft()[keyName] || '').trim()
    if (!value) return
    try {
      await axios.put(`/api/mcp/keys/${encodeURIComponent(keyName)}`, { value })
      setKeyDraft({ ...keyDraft(), [keyName]: '' })
      setMsg(null)
      toast.success(t('mcp.key_saved_msg'))
      await loadAll({ silent: true })
      notifyChange('mcp')
    } catch (e) {
      setMsg({ kind: 'error', text: errorMessage(e) })
    }
  }

  async function removeKey(keyName) {
    try {
      await axios.delete(`/api/mcp/keys/${encodeURIComponent(keyName)}`)
      await loadAll({ silent: true })
      notifyChange('mcp')
    } catch (e) {
      setMsg({ kind: 'error', text: errorMessage(e) })
    }
  }

  cleanEvent(listen(SYSTEM_CHANGED, what=>{ if(what==='mcp') loadAll({silent:true}) }))
  async function loadAll(opts = {}) {
    // El spinner solo en la carga inicial. En un refresco tras activar un
    // servidor, sustituir la lista por el spinner colapsa el DOM y el scroll
    // salta al principio, perdiendo al usuario de vista.
    if (!opts.silent) setLoading(true)
    const [srv, st, dg] = await Promise.allSettled([
      axios.get('/api/mcp/servers').then(r => r.data),
      axios.get('/api/mcp/status').then(r => r.data),
      axios.get('/api/mcp/diagnose').then(r => r.data),
    ])
    if (srv.status === 'fulfilled') setStore('servers', reconcile(srv.value.servers || [], { key: 'id' }))
    if (st.status === 'fulfilled')  setStatus(st.value)
    if (dg.status === 'fulfilled')  setDiag(dg.value)
    if (!opts.silent) setLoading(false)
    return srv.status === 'fulfilled'
  }

  async function toggle(id, enabled) {
    setBusy(id)
    setMsg(!enabled ? { kind: 'warn', text: t('mcp.connecting_first') } : null)
    try {
      const r = await axios.put(`/api/mcp/servers/${id}`, { enabled: !enabled })
      // Preferir la clave traducible; el texto del backend es solo respaldo.
      const texto = r.data.message_key
        ? t(r.data.message_key).replace('{count}', r.data.message_args?.count ?? '')
        : (r.data.message || t('mcp.done'))
      if (r.data.connected) { setMsg(null); toast.success(texto) }
      else setMsg({ kind:'warn', text:texto })
      await loadAll({ silent: true })
      notifyChange('mcp')
    } catch (e) {
      setMsg({ kind: 'error', text: errorMessage(e) })
    } finally {
      setBusy(null)
    }
  }

  const [catalog, setCatalog] = createSignal(false)
  const [phase, setPhase] = createSignal('')
  let savedScroll = 0, trigger, back
  let leaving
  cleanEvent(() => leaving?.cancel())
  async function navigate(show, el) {
    if (leaving) return
    const panel = el.closest('.mcp-subview')
    if (!show && panel?.animate && !document.body.classList.contains('no-anim') &&
        !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      leaving = panel.animate([{opacity:1,transform:'none'}, {opacity:0,transform:'translateX(10px)'}],
        {duration:150,easing:'ease-in'})
      try { await leaving.finished } catch { return } finally { leaving = null }
      if (!el.isConnected) return
    }
    const scroller = el.closest('.cfg-content')
    if (show) savedScroll = scroller?.scrollTop || 0
    setCatalog(show)
    requestAnimationFrame(() => {
      const button = show ? back : trigger
      if (!button?.isConnected) return
      button.focus({preventScroll:true})
      if (scroller) scroller.scrollTop = show ? 0 : savedScroll
    })
  }
  async function reconnect() {
    setPhase('pending')
    setReconnecting(true)
    setMsg(null)
    try {
      const response = await axios.post('/api/mcp/reload')
      if (!response.data.success || !await loadAll({ silent: true })) throw new Error(t('sec.load_error'))
      if (warningCount()) throw new Error(t('mcp.enabled_not_connected'))
      setPhase('ok')
      toast.success(t('mcp.reconnected'))
      notifyChange('mcp')
    } catch (e) {
      setPhase('error')
      setMsg({ kind: 'error', text: t('mcp.reconnect_err') + errorMessage(e) })
    } finally {
      setReconnecting(false)
    }
  }

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(t('dg.copied'))
    } catch { toast.error(t('dg.copy_error')) }
  }

  const totalTools = () => status()?.total_tools || 0
  const connectedCount = () => servers().filter(s => s.connected).length
  const warningCount = () => servers().filter(s => s.enabled && !s.connected).length

  return (
    <div class="panel-page">
      <div hidden={catalog()}>
      <div class="panel-page-header">
        <div>
          <div data-mcp-ui="title-row"><div class="panel-page-title">{t('mcp16.title')}</div><InfoButton title={t('mcp16.title')} intro={t('info.mcp.intro')} tip={t('info.mcp.tip')} items={[
            { h: t('info.mcp.1h'), d: t('info.mcp.1d') },
            { h: t('info.mcp.2h'), d: t('info.mcp.2d') },
            { h: t('info.mcp.3h'), d: t('info.mcp.3d') },
            { h: t('info.mcp.4h'), d: t('info.mcp.4d') },
          ]} /></div>
          <div class="panel-page-sub">{t('ui2.mcp_connect')}</div>
        </div>
        <button ref={trigger} class="btn btn-glass" onClick={e => navigate(true,e.currentTarget)}>{t('cat.title')} →</button>
        <button class="btn btn-glass mcp-reload" aria-label={t('mcp.reconnect')} title={t('mcp.reconnect')} data-state={phase()} onClick={reconnect} disabled={reconnecting() || !!busy()}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d={phase()==='ok' ? 'M4 12l5 5L20 6' : 'M21 4v6h-6 M21 10a9 9 0 1 0 0 5'}/>
          </svg>
        </button>
      </div>

      <Show when={changeRows().length > 0}>
        <div class="mcp-changes" role="alert" data-mcp-ui="changes">
          <div data-mcp-ui="emphasis">{t('mcp.changes_title')}</div>
          <div data-mcp-ui="change-hint">{t('mcp.changes_hint')}</div>
          <For each={changeRows()}>{(r) => (
            <SettingsFold title={<>
                <b>{r.sid}</b> · {r.name} · <span>{r.kind === 'new' ? t('mcp.change_new') : r.kind === 'revisar' ? t('mcp.change_review') : t('mcp.change_changed')}</span>
              </>}>
              <pre data-mcp-ui="diff">{r.diff}</pre>
              <button class="btn btn-primary" onClick={() => approveChange(r.sid, r.name, r.fp)}>{t('mcp.change_approve')}</button>
            </SettingsFold>
          )}</For>
        </div>
      </Show>

      {/* KPIs */}
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">{t('mcp.tools_kpi')}</div>
          <div class="kpi-val" data-mcp-ui="blue">{totalTools()}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">{t('common.connected')}</div>
          <div class="kpi-val" data-mcp-ui="green">{connectedCount()}</div>
        </div>
        <Show when={warningCount() > 0}>
          <div class="kpi-card">
            <div class="kpi-label">{t('ui2.with_warning')}</div>
            <div class="kpi-val" data-mcp-ui="amber">{warningCount()}</div>
          </div>
        </Show>
        <div class="kpi-card">
          <div class="kpi-label">{t('mcp.configured')}</div>
          <div class="kpi-val" data-mcp-ui="secondary">{servers().length}</div>
        </div>
      </div>

      <Show when={msg()}>
        {/* VIS-11: el tipo va en el mensaje ({kind, text}); antes se adivinaba con startsWith('Error') */}
        <div class={`banner banner-${msg().kind === 'error' ? 'error' : msg().kind === 'ok' ? 'ok' : 'warn'}`}>
          {msg().kind === 'ok' ? '✓ ' : ''}{msg().text}
        </div>
      </Show>

      {/* Aviso de runtime faltante: es la causa más común de que NINGÚN
          servidor conecte, y sin decirlo el usuario no puede resolverlo. */}
      <McpRemote />

      <Show when={diag() && Object.values(diag().runtimes || {}).some(r => !r.available)}>
        <div class="banner banner-warn" data-mcp-ui="warning">
          <div data-mcp-ui="emphasis">{t('mcp.runtime_missing')}</div>
          <For each={Object.values(diag().runtimes || {}).filter(r => !r.available)}>{r => (
            <div data-mcp-ui="runtime">
              <code data-mcp-ui="mono">{r.tool}</code>
              <Show when={r.tool === 'uvx'}
                    fallback={<span data-mcp-ui="hint">{r.install_hint}</span>}>
                <button class="btn btn-glass" data-mcp-ui="install"
                        disabled={installing() === 'uv'}
                        onClick={() => installRuntime('uv')}>
                  {installing() === 'uv' ? t('mcp.installing_short') : t('mcp.install_now')}
                </button>
              </Show>
            </div>
          )}</For>
        </div>
      </Show>

      {/* Lista de servidores */}
      <Show when={!loading()} fallback={<div data-mcp-ui="loading"><span class="spin" /></div>}>
        <Show when={servers().length > 0} fallback={
          <div class="card" data-mcp-ui="empty">
            <div data-mcp-ui="empty-icon">⬡</div>
            <div data-mcp-ui="empty-title">{t('ui2.no_servers')}</div>
            <div data-mcp-ui="secondary-label">{t('ui2.check_mcp_yaml')}</div>
          </div>
        }>
          <div class="mcp-tiles"><For each={servers()}>
            {(srv) => {
              const _nk = `mcps.${srv.id}.label`; const _nv = t(_nk); const name = _nv !== _nk ? _nv : (srv.label || srv.id)
              const install = srv.install || ''
              const needsKey = (srv.requires_key || []).length > 0
              const missingKeys = () => (srv.requires_key || []).filter(k => !(srv.keys_status || {})[k])
              const allKeysSet = () => needsKey && missingKeys().length === 0
              return (
                <ConnectorTile id={srv.id} icon={<BrandIcon id={srv.id} name={name} />} name={name}
                  state={srv.connected ? 'online' : srv.enabled ? 'warning' : ''}
                  stateLabel={t(srv.connected ? 'mcp.connected_n' : srv.enabled ? 'mcp.enabled_not_connected' : 'sec.v_off')}>
                    <div data-mcp-ui="grow">
                      <div data-mcp-ui="heading">
                        <Show when={srv.connected}>
                          <span data-mcp-ui="badge-ok">
                            {t('mcp.connected_n')} · {srv.tool_count} tools
                          </span>
                        </Show>
                        <Show when={srv.enabled && !srv.connected}>
                          <span data-mcp-ui="badge-warn">
                            {t('mcp.enabled_not_connected')}
                          </span>
                        </Show>
                        <Show when={needsKey}>
                          <span data-view="mcppanel-0" style={`--mcppanel-0-background:${allKeysSet()?'rgba(52,211,153,0.15)':'var(--inset-surface)'};--mcppanel-0-color:${allKeysSet()?'var(--green)':'var(--text-3)'}`}
                                title={`${t('mcp.requires')}: ${(srv.requires_key||[]).join(', ')}`}>
                            {allKeysSet() ? t('mcp.key_set') : t('mcp.needs_key')}
                          </span>
                        </Show>
                        <Show when={srv.runtime}>
                          <span data-mcp-ui="badge">
                            {srv.runtime === 'python' ? 'Python · uvx' : 'Node · npx'}
                          </span>
                        </Show>
                      </div>
                      <div data-mcp-ui="subtitle">{(() => { const k=`mcps.${srv.id}.desc`; const v=t(k); return v!==k?v:(srv.description||name) })()}</div>

                      <Show when={srv.tools && srv.tools.length > 0}>
                        <div data-mcp-ui="tags">
                          <For each={srv.tools.slice(0, 8)}>
                            {(t) => <span data-mcp-ui="badge-code">{t}</span>}
                          </For>
                        </div>
                      </Show>

                      <Show when={srv.error && srv.enabled && !srv.connected}>
                        <div data-mcp-ui="danger-box">
                          <strong data-mcp-ui="danger">{t('mcp.why_failed')}:</strong> {srv.error}
                        </div>
                      </Show>

                      <Show when={needsKey}>
                        <div data-mcp-ui="code-box">
                          <div data-mcp-ui="details">
                            {t('mcp.key_help')}
                            <Show when={srv.risk === 'high'}>
                              <span class="mcp-badge mcp-badge-risk">{t('mcp.risk_high')}</span>
                            </Show>
                            <Show when={srv.setup === 'manual'}>
                              <span class="mcp-badge">{t('mcp.manual_setup')}</span>
                            </Show>
                            <Show when={safeHttp(srv.docs)}>
                              {' '}<a href={safeHttp(srv.docs)} target="_blank" rel="noopener noreferrer"
                                     data-mcp-ui="link">{t('mcp.get_key')} →</a>
                            </Show>
                          </div>
                          <For each={srv.requires_key || []}>{(k) => (
                            <div data-mcp-ui="header-meta">
                              <code data-mcp-ui="note">{k}</code>
                              <Show when={(srv.keys_status||{})[k]}
                                    fallback={
                                <>
                                  <input aria-label={t('mcp.key_ph')} type="password" placeholder={t('mcp.key_ph')}
                                         value={keyDraft()[k] || ''}
                                         onInput={e => setKeyDraft({ ...keyDraft(), [k]: e.target.value })}
                                         data-mcp-ui="field" />
                                  <button class="btn btn-glass" data-mcp-ui="retry"
                                          onClick={() => saveKey(k)}>{t('mcp.key_save')}</button>
                                </>
                              }>
                                <span data-mcp-ui="success">✓ {t('mcp.key_configured')}</span>
                                <button class="btn btn-ghost" data-mcp-ui="mini"
                                        onClick={() => removeKey(k)}>{t('mcp.key_remove')}</button>
                              </Show>
                            </div>
                          )}</For>
                        </div>
                      </Show>

                      {/* Comando de instalación */}
                      <Show when={!srv.connected && install}>
                        <div data-mcp-ui="command">
                          <code data-mcp-ui="command-text">{install}</code>
                          <button aria-label={t('emb.copy')} onClick={() => copy(install)} data-mcp-ui="copy">
                            ⎘
                          </button>
                        </div>
                      </Show>

                      {/* NEW-56: perfil de aislamiento (persistente; se aplica al arrancar) */}
                      <IsolationPicker kind="mcp" name={srv.id} />

                      {/* Toggle */}
                      <button
                        onClick={() => toggle(srv.id, srv.enabled)}
                        disabled={!!busy() || reconnecting()}
                        class={srv.enabled ? 'btn btn-danger' : 'btn btn-primary'}
                        data-mcp-ui="small"
                      >
                        {busy() === srv.id ? <span class="spin" /> : (srv.enabled ? t('mcp.deactivate') : t('mcp.activate'))}
                      </button>
                    </div>
                </ConnectorTile>
              )
            }}
          </For></div>
        </Show>
      </Show>

      </div>
      <Show when={catalog()}>
        <div class="mcp-subview">
          <button ref={back} class="btn btn-glass" onClick={e => navigate(false,e.currentTarget)}>← {t('studio.back')}</button>
          <Suspense fallback={<div data-mcp-ui="loading"><span class="spin" /></div>}>
            <CatalogSection onInstalled={() => { loadAll({ silent: true }); notifyChange('mcp') }} />
          </Suspense>
        </div>
      </Show>
    </div>
  )
}


/* ── NEW-56: perfiles de aislamiento por componente ─────────────────────────────────────────────────────────────── */
export const ISO_PROFILES = ['solo-lectura', 'sin-red', 'red-limitada', 'escritura-en-carpeta']
export const isoLabel = (p) => t(`iso.p_${String(p || 'none').replace(/-/g, '_')}`)
let _isoCache = null
const isoInfo = () => (_isoCache ||= axios.get('/api/mcp/isolation').then(r => r.data).catch(() => null))

export function IsolationPicker(props) {
  // Señal y no createResource: leer un recurso pendiente suspendía todo Ajustes y, al volver, la página aparecía desde arriba
  const [info, setInfo] = createSignal(null)
  const refetch = async () => setInfo(await isoInfo())
  onMount(refetch)
  const [note, setNote] = createSignal('')
  const [doms, setDoms] = createSignal(null)
  const [editing, setEditing] = createSignal(false)
  const domainText = () => doms() ?? (current()?.domains || []).join(', ')
  const current = () => (((info() || {}).assignments || {})[props.kind] || {})[props.name] || null
  const effective = (p) => (((info() || {}).effective || {})[p] || {}).native
  async function save(profile, domains) {
    try {
      const body = { profile: profile || null, domains: profile === 'red-limitada' ? domains : [] }
      await axios.put(`/api/mcp/isolation/${props.kind}/${encodeURIComponent(props.name)}`, body)
      _isoCache = null; await refetch(); setEditing(false); setDoms(null); setNote(''); toast.success(t('iso.saved'))
    } catch (e) { setNote(errorMessage(e)) }
  }
  return (
    <div class="iso-picker" data-mcp-ui="toolbar">
      <span>{t('iso.title')}</span>
      <Dropdown ariaLabel={t('iso.title')} value={editing() ? 'red-limitada' : current()?.profile || ''}
        options={[{id:'',label:t('iso.p_none')}, ...ISO_PROFILES.map(id => ({id,label:isoLabel(id)}))]}
        onPick={v => { setEditing(v === 'red-limitada'); if (v !== 'red-limitada') save(v, []); else setNote(t('iso.domains')) }} />
      <Show when={current()?.profile === 'red-limitada' || editing()}>
        <input type="text" placeholder={t('iso.domains')} aria-label={t('iso.domains')}
          value={domainText()} onInput={(e) => setDoms(e.currentTarget.value)} />
        <button class="btn btn-glass" onClick={() => save('red-limitada', domainText().split(',').map(x => x.trim()).filter(Boolean))}>{t('common.save')}</button>
      </Show>
      <Show when={current() && props.kind === 'mcp' && effective(current().profile) && !effective(current().profile).ok && current().profile !== 'red-limitada'}>
        <span class="mcp-badge mcp-badge-risk" title={effective(current().profile).reason || ''}>{t('iso.unenforceable')}</span>
      </Show>
      <Show when={note()}><span role="status" data-mcp-ui="muted">{note()}</span></Show>
    </div>
  )
}

/* ── NEW-61: catálogo de servidores MCP con revisión previa ───────────────────────────────────────────────────── */
const netLabel = (mode) => mode === 'none' ? t('iso.p_sin_red') : t(`cat.net_${mode || 'desconocida'}`)

/** Ficha de revisión: origen, versión, licencia, herramientas, red, claves y avisos ANTES de instalar. El texto del autor
 *  se muestra como texto no verificado; nada de la ficha configura permisos ni arranca procesos. */
export function CatalogReview(props) {
  const [rv] = createResource(() => props.source && props.id && { source: props.source, id: props.id },
    async (b) => (await axios.post('/api/mcp/catalog/review', b)).data)
  const [profile, setProfile] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  const [err, setErr] = createSignal('')
  const e = () => (rv() || {}).entry || {}
  const prof = () => profile() || ((rv() || {}).recommended_isolation || {}).profile || 'sin-red'
  const d = () => (rv() || {}).diff || {}
  const differs = (pair) => Array.isArray(pair) && pair[0] !== pair[1]
  const changed = () => !!(d().widens || (d().tools_removed || []).length || differs(d().version) || differs(d().commit))
  async function install() {
    setBusy(true); setErr('')
    try {
      const r = (await axios.post('/api/mcp/catalog/install', { source: props.source, id: props.id, review_token: rv().review_token,
        profile: prof(), domains: prof() === 'red-limitada' ? e().network.domains : [] })).data
      props.onInstalled && props.onInstalled(r)
    } catch (x) { setErr(errorMessage(x)) } finally { setBusy(false) }
  }
  return (
    <div class="card cat-review" role="region" aria-label={t('sec.review')}>
      <Show when={!rv.loading} fallback={<span class="spin" />}>
        <Show when={!rv.error} fallback={<div class="banner banner-error">{errorMessage(rv.error)}</div>}>
          <div data-mcp-ui="actions">
            <strong>{e().name}</strong><span>{e().display_publisher}</span><code data-mcp-ui="micro">{e().id}</code>
            <Show when={props.onClose}><button class="btn btn-ghost" onClick={props.onClose}>{t('common.close')}</button></Show>
          </div>
          <Show when={rv().lookalike_warning}>
            <div class="banner banner-warn" role="alert">{t('cat.lookalike')}: {(e().lookalike_of || []).join(', ')}</div>
          </Show>
          <dl class="cat-facts" data-mcp-ui="definition">
            <dt>{t('cat.repo')}</dt><dd>{e().repo || t('sys.val_unknown')}</dd>
            <dt>{t('cat.version')}</dt><dd>{[e().version, e().commit].filter(Boolean).join(' · ') || t('sys.val_unknown')}</dd>
            <dt>{t('emb.col_lic')}</dt><dd>{e().license || t('sys.val_unknown')}</dd>
            <dt>{t('sm.net')}</dt><dd>{netLabel((e().network || {}).mode)}{((e().network || {}).domains || []).length ? `: ${e().network.domains.join(', ')}` : ''}</dd>
            <dt>{t('cat.keys')}</dt><dd>{(e().requires_key || []).join(', ') || '—'}</dd>
            <dt>{t('imp.k_command')}</dt><dd><code data-mcp-ui="micro">{e().image || (e().command || []).join(' ')}</code></dd>
            <dt>{t('side.tools')}</dt><dd>{(e().tools || []).map(x => x.name).join(', ') || '—'}</dd>
          </dl>
          <Show when={(e().warnings || []).length}>
            <ul class="cat-warn" data-mcp-ui="caution"><For each={e().warnings}>{(w) => <li>{w}</li>}</For></ul>
          </Show>
          <Show when={e().description}>
            <div data-mcp-ui="hint"><em>{t('cat.untrusted')}:</em> {e().description}</div>
          </Show>
          <Show when={rv().installed}>
            <CatalogDiff diff={d()} />
          </Show>
          <div data-mcp-ui="meta">
            <span>{t('iso.title')}</span>
            <Dropdown ariaLabel={t('iso.title')} value={prof()} onPick={setProfile}
              options={ISO_PROFILES.map(id => ({id,label:isoLabel(id)}))} />
            <button class="btn btn-primary" disabled={busy() || (rv().installed && !changed())} onClick={install}>
              {rv().installed ? t('common.refresh') : t('cust.install')}</button>
          </div>
          <div data-mcp-ui="hint">{t('cat.install_note')}</div>
          <Show when={err()}><div class="banner banner-error">{err()}</div></Show>
        </Show>
      </Show>
    </div>
  )
}

export function CatalogDiff(props) {
  // Diff compacto sin textos nuevos: + añadido, − quitado, ~ cambiado (herramientas/esquemas, red, claves y comando)
  const d = () => props.diff || {}
  const tools = () => [...(d().tools_added || []).map(x => `+ ${x}`), ...(d().tools_removed || []).map(x => `− ${x}`),
    ...(d().schemas_changed || []).map(x => `~ ${x}`)]
  const net = () => d().network_widens && Array.isArray(d().network) ? d().network[1] : null
  return (
    <ul class="cat-diff" data-mcp-ui="micro">
      <Show when={tools().length}><li><b>{t('side.tools')}</b>: {tools().join(', ')}</li></Show>
      <Show when={net()}><li><b>{t('sm.net')}</b>: + {netLabel(net().mode)} {(net().domains || []).join(', ')}</li></Show>
      <Show when={(d().keys_added || []).length}><li><b>{t('cat.keys')}</b>: + {d().keys_added.join(', ')}</li></Show>
      <Show when={d().command_changed}><li><b>{t('imp.k_command')}</b>: ~</li></Show>
    </ul>
  )
}

export function CatalogSection(props) {
  const [sources, { refetch: refetchSources }] = createResource(async () => (await axios.get('/api/mcp/catalog/sources')).data.sources || [])
  const [q, setQ] = createSignal('')
  const [entries, { refetch: refetchEntries }] = createResource(q, async (qq) => (await axios.get('/api/mcp/catalog', { params: { q: qq } })).data.entries || [])
  const [updates, { refetch: refetchUpdates }] = createResource(async () => (await axios.get('/api/mcp/catalog/updates')).data.updates || [])
  const [open, setOpen] = createSignal(null)
  const [form, setForm] = createSignal({ label: '', location: '' })
  const [msg, setMsg] = createSignal('')
  const run = async (fn) => { setMsg(''); try { await fn() } catch (e) { setMsg(errorMessage(e)) } }
  const addSource = () => run(async () => {
    const loc = form().location.trim()
    await axios.post('/api/mcp/catalog/sources', { label: form().label, kind: /^https:\/\//.test(loc) ? 'url' : 'file', location: loc })
    setForm({ label: '', location: '' }); refetchSources()
  })
  const refresh = (id) => run(async () => { await axios.post(`/api/mcp/catalog/sources/${id}/refresh`); refetchSources(); refetchEntries(); refetchUpdates() })
  const remove = (id) => run(async () => { await axios.delete(`/api/mcp/catalog/sources/${id}`); refetchSources(); refetchEntries() })
  return (
    <section class="cat-section" aria-labelledby="cat-title" data-mcp-ui="section">
      <h3 id="cat-title" class="panel-page-title">{t('cat.title')}</h3>
      <div class="panel-page-sub">{t('cat.hint')}</div>
      <Show when={msg()}><div class="banner banner-error">{msg()}</div></Show>

      <For each={sources.latest || []}>{(s) => (
        <div data-mcp-ui="compact-row">
          <strong>{s.label}</strong>
          <span data-mcp-ui="muted">{s.builtin ? t('cust.by_andromeda') : (s.fetched_at ? `(${s.entries})` : '—')}</span>
          <Show when={!s.builtin}>
            <button class="btn btn-glass" onClick={() => refresh(s.id)}>{t('common.refresh')}</button>
            <button class="btn btn-ghost" onClick={() => remove(s.id)}>{t('pd.remove')}</button>
          </Show>
        </div>
      )}</For>
      <div data-mcp-ui="entries">
        <input type="text" placeholder={t('sch.name')} aria-label={t('sch.name')} value={form().label} onInput={(e) => setForm({ ...form(), label: e.currentTarget.value })} />
        <input type="text" placeholder={'https://… | /ruta.json'} aria-label={'https://… | /ruta.json'} value={form().location} onInput={(e) => setForm({ ...form(), location: e.currentTarget.value })} />
        <button class="btn btn-glass" disabled={!form().location.trim()} onClick={addSource}>{t('cust.add')}</button>
      </div>

      <Show when={(updates.latest || []).some(u => u.status !== 'up_to_date')}>
        <For each={(updates.latest || []).filter(u => u.status !== 'up_to_date')}>{(u) => (
          <SettingsFold title={<>{u.entry} · <span class={u.status === 'update_needs_review' ? 'mcp-badge mcp-badge-risk' : 'mcp-badge'}>{t(`cat.${u.status}`)}</span></>}>
            <Show when={u.diff}><CatalogDiff diff={u.diff} /></Show>
            <Show when={u.source}><button class="btn btn-glass" onClick={() => setOpen({ source: u.source, id: u.entry })}>{t('sec.review')}</button></Show>
          </SettingsFold>
        )}</For>
      </Show>

      <input class="cust-search" type="search" placeholder={t('cust.search')} aria-label={t('cust.search')} value={q()} onInput={(e) => setQ(e.currentTarget.value)} />
      <Show when={open()}>
        <CatalogReview source={open().source} id={open().id} onClose={() => setOpen(null)}
          onInstalled={() => { setOpen(null); refetchUpdates(); props.onInstalled && props.onInstalled() }} />
      </Show>
      <div class="disc-rows" role="list">
        <For each={(entries.latest || []).slice(0, 60)}>{(e) => (
          <div class="disc-row" role="listitem">
            <button class="disc-row-main" onClick={() => setOpen({ source: e.source, id: e.id })}>
              <span class="cust-name">{e.name}</span>
              <span class="cust-meta">{[e.id, e.version, e.license || t('sys.val_unknown'), netLabel(e.network.mode)].filter(Boolean).join(' · ')}</span>
              <Show when={(e.lookalike_of || []).length}><span class="mcp-badge mcp-badge-risk">{t('cat.lookalike')}: {e.lookalike_of.join(', ')}</span></Show>
            </button>
            <button class="cust-add" onClick={() => setOpen({ source: e.source, id: e.id })}>{t('sec.review')}</button>
          </div>
        )}</For>
      </div>
    </section>
  )
}
