/**
 * EnvironmentPane.jsx — Panel «Entornos» de Andromeda Code (UI-B): el entorno elegido con un estado CLARO y su acción.
 * - No instalado → «Cómo instalarlo»: orden exacta y, si hay paquete (brew/winget), el asistente de instalación (NEW-50: plan con la
 *   orden y su huella → se aprueba → se ejecuta con registro). Xcode, apt… solo se enseñan.
 * - Motor de contenedores parado → «Arrancar» abre OrbStack/Docker/Podman. Apagado → Arrancar. Arrancando → indicador y sondeo
 *   rápido. Encendido → Apagar, pantalla en vivo (simuladores, cada 1,5 s mientras se ve), captura a Descargas, ejecutar un comando
 *   (contenedor, Android, simulador iOS, Parallels), abrir una URL e instalar una app (.app/.apk de la carpeta) en el simulador.
 * - Confirmaciones EN LÍNEA (window.confirm no siempre aparece en WKWebView: antes «Arrancar» no hacía nada en el Mac).
 * - Errores con texto traducido y acción (Reintentar), nunca texto suelto.
 *
 * Props: { envId, onChange(id, env), visible: () => bool (por defecto true) }
 */
import { createSignal, createResource, createEffect, Show, onCleanup } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import '../styles/environments.css'
import EnvProfiles from './EnvProfiles.jsx'
import EnvironmentPicker, { fetchEnvironments, startEnvironment } from './EnvironmentPicker.jsx'
import { t } from '../stores/i18n.js'
import { usableFolderId } from '../stores/codeFolders.js'
import { errorMessage } from '../services/errors.js'
import { saveBlobFile } from '../services/download.js'
import { elegido, acciones, iconOf, subtitulo, labelOf, actionUrl, screenUrl, SCREEN_MS, fase, extras, installStep, pollMs, splitArgs, envErrKey } from '../services/environments.js'

export default function EnvironmentPane(props) {
  const [list, { refetch }] = createResource(() => fetchEnvironments(false), { initialValue: [] })
  const env = () => elegido(list(), props.envId || 'local')
  const visible = () => (props.visible ? props.visible() : true)
  const [shot, setShot] = createSignal('')
  const [err, setErr] = createSignal(null)          // {key, retry}
  const [busy, setBusy] = createSignal('')
  const [ask, setAsk] = createSignal('')            // start | stop | engine | install: confirmación en línea
  const [plan, setPlan] = createSignal(null)        // asistente NEW-50 {id, steps, status}
  const [cmd, setCmd] = createSignal('')
  const [out, setOut] = createSignal(null)
  const [url, setUrl] = createSignal('')
  const [app, setApp] = createSignal('')
  let timer = null
  let poll = null
  let ultimo = ''

  const soltar = () => { if (ultimo) { URL.revokeObjectURL(ultimo); ultimo = '' } }
  const capturar = async () => {
    const e = env()
    if (!e || !acciones(e).screen) return
    try {
      const r = await axios.get(screenUrl(e.id), { responseType: 'blob' })
      const u = URL.createObjectURL(r.data)
      soltar(); ultimo = u; setShot(u)
    } catch { /* la siguiente vuelta lo intenta otra vez */ }
  }
  createEffect(() => {
    clearInterval(timer); timer = null
    if (visible() && env() && acciones(env()).screen) { capturar(); timer = setInterval(capturar, SCREEN_MS) } else { soltar(); setShot('') }
  })
  // mientras arranca (o con el panel a la vista) se vuelve a preguntar: el estado pasa solo a «Encendido»
  createEffect(() => { clearInterval(poll); const e = env(); if (visible() && e && e.kind !== 'local') poll = setInterval(async () => { if (fase(e) === 'starting') await fetchEnvironments(true).catch(() => {}); refetch() }, pollMs(e)) })
  onCleanup(() => { clearInterval(timer); clearInterval(poll); soltar() })
  createEffect(() => { props.envId; setAsk(''); setErr(null); setOut(null); setPlan(null) })

  async function run(name, fn, accion) {
    setErr(null); setBusy(name); setAsk('')
    try { await fn(); await fetchEnvironments(true).catch(() => {}); refetch() } catch (e) {
      const reason = e?.response?.data?.reason
      setErr({ text: reason ? t(envErrKey(reason, accion)) : errorMessage(e), retry: () => run(name, fn, accion) })
    } finally { setBusy('') }
  }
  // AME-030: exec/install exigen un recibo de un solo uso ligado a entorno + acción + payload (la orden exacta que se confirma)
  async function conRecibo(accion, payload) {
    const r = (await axios.post(actionUrl(env().id, 'receipt'), { confirm: true, action: accion, ...payload })).data
    return axios.post(actionUrl(env().id, accion), { confirm: true, receipt: r.receipt, ...payload })
  }
  const arrancar = () => run('start', () => startEnvironment(env()), 'start')
  const apagar = () => run('stop', () => axios.post(actionUrl(env().id, 'stop'), { confirm: true }), 'stop')
  const ejecutar = () => {
    const argv = splitArgs(cmd())
    if (!argv || !argv.length) return
    run('exec', async () => { setOut((await conRecibo('exec', { argv })).data) }, 'exec')
  }
  const abrirUrl = () => url().trim() && run('url', () => axios.post(actionUrl(env().id, 'open-url'), { confirm: true, url: url().trim() }), 'url')
  const instalarApp = () => app().trim() && run('app', () => conRecibo('install', { folder: usableFolderId(), path: app().trim() }), 'app')
  async function captura() {
    try { const r = await axios.get(screenUrl(env().id), { responseType: 'blob' }); await saveBlobFile(`${labelOf(env(), t).replace(/[^\w.-]+/g, '-')}.png`, r.data) } catch (e) { setErr({ text: errorMessage(e) }) }
  }
  // NEW-50: plan (enseña la orden exacta) → aprobar por huella → ejecutar; se consulta hasta que termina
  async function planear() {
    setErr(null)
    try { setPlan((await axios.post('/api/models/setup/plan', { steps: [installStep(env())] })).data) } catch (e) { setErr({ text: errorMessage(e) }) }
  }
  async function instalar() {
    const p = plan(); if (!p) return
    setBusy('install')
    try {
      let w = (await axios.post(`/api/models/setup/${p.id}/run`, { approved: p.steps.map(s => s.fingerprint) })).data
      for (let i = 0; i < 600 && w && !['done', 'failed', 'cancelled', 'error'].includes(w.status); i++) {
        await new Promise(r => setTimeout(r, 2000)); w = (await axios.get(`/api/models/setup/${p.id}`)).data
      }
      setPlan(w); await fetchEnvironments(true).catch(() => {}); refetch()
    } catch (e) { setErr({ text: errorMessage(e), retry: instalar }) } finally { setBusy('') }
  }

  const ConfirmRow = (p) => (
    <div class="env-note" role="alertdialog" aria-label={p.text}><Icon name="info" size={13} /><span>{p.text}</span>
      <button class="btn btn-glass" onClick={p.ok}>{p.label}</button><button class="btn btn-ghost" onClick={() => setAsk('')}>{t('common.cancel')}</button></div>
  )
  const nombre = () => labelOf(env(), t)

  return (
    <section class="envpane" aria-label={t('env.pane_title')}>
      <header class="env-bar">
        <EnvironmentPicker value={props.envId} onChange={(id, e) => { props.onChange?.(id, e); refetch() }} />
        <span class="env-flex" />
        <Show when={env() && (acciones(env()).start || extras(env()).engine)}>
          <button type="button" class="btn btn-glass" disabled={!!busy()} onClick={() => setAsk('start')}><Icon name="play" size={13} />{t('env.start')}</button>
        </Show>
        <Show when={env() && acciones(env()).stop}>
          <button type="button" class="btn btn-glass" disabled={!!busy()} onClick={() => setAsk('stop')}><Icon name="power" size={13} />{t('env.stop')}</button>
        </Show>
        <Show when={shot()}><button class="env-ib" aria-label={t('ui.shot')} title={t('ui.shot')} onClick={captura}><Icon name="image" size={14} /></button></Show>
        <button class="env-ib" aria-label={t('env.refresh')} title={t('env.refresh')} onClick={async () => { await fetchEnvironments(true).catch(() => {}); refetch() }}><Icon name="refresh" size={14} /></button>
      </header>
      <Show when={ask() === 'start'}><ConfirmRow text={t('env.confirm_start').replace('{name}', nombre())} label={t('env.start')} ok={arrancar} /></Show>
      <Show when={ask() === 'stop'}><ConfirmRow text={t('env.confirm_stop').replace('{name}', nombre())} label={t('env.stop')} ok={apagar} /></Show>
      <Show when={err()}>
        <div class="env-note warn" role="alert"><Icon name="warning" size={13} /><span>{err().text}</span>
          <Show when={err().retry}><button class="btn btn-ghost" onClick={err().retry}>{t('err.retry')}</button></Show></div>
      </Show>
      <Show when={env()}>
        <div class="envpane-body">
          <Show when={shot()} fallback={
            <div class="env-empty" data-phase={fase(env())}>
              <Icon name={iconOf(env().kind)} size={28} />
              <b>{nombre()}</b>
              <span class="env-sub">{fase(env()) === 'starting' || busy() === 'start' ? <><span class="spin" /> {t('env.starting')}</> : (subtitulo(env(), t) || t('env.local_desc'))}</span>
              <Show when={fase(env()) === 'booted' && env().kind !== 'local' && !env().can_screen}><span class="env-sub">{t('env.own_window')}</span></Show>
              <Show when={fase(env()) === 'missing' && (extras(env()).hint || extras(env()).install)}>
                <div class="env-card">
                  <b>{t('env.how')}</b>
                  <Show when={extras(env()).hint}><code class="env-code">{extras(env()).hint}</code></Show>
                  <Show when={extras(env()).install && !plan()}><button class="btn btn-glass" onClick={planear}><Icon name="download" size={13} />{t('cust.install')} · {env().install.pkg}</button></Show>
                  <Show when={plan()}>
                    <code class="env-code">{(plan().steps || []).map(s => s.command).join('\n')}</code>
                    <Show when={plan().status === 'planned'}>
                      <div class="env-acts"><button class="btn btn-glass" disabled={busy() === 'install'} onClick={instalar}>{busy() === 'install' ? <span class="spin" /> : t('cust.install')}</button>
                        <button class="btn btn-ghost" onClick={() => setPlan(null)}>{t('common.cancel')}</button></div>
                    </Show>
                    <Show when={plan().status !== 'planned'}><span class="env-sub">{plan().status}</span></Show>
                  </Show>
                </div>
              </Show>
            </div>
          }>
            <img class="envpane-screen" src={shot()} alt={t('env.screen_alt').replace('{name}', nombre())} />
          </Show>
        </div>
        <Show when={extras(env()).url || extras(env()).app || extras(env()).exec}>
          <div class="env-tools">
            <Show when={extras(env()).url}>
              <form class="env-row" onSubmit={(e) => { e.preventDefault(); abrirUrl() }}>
                <Icon name="globe" size={13} /><input class="env-url" value={url()} onInput={(e) => setUrl(e.currentTarget.value)} placeholder={t('env.url_ph')} aria-label={t('env.url_ph')} spellcheck={false} />
                <button class="btn btn-glass" type="submit" disabled={!url().trim() || !!busy()}>{t('sto.open')}</button>
              </form>
            </Show>
            <Show when={extras(env()).app}>
              <form class="env-row" onSubmit={(e) => { e.preventDefault(); instalarApp() }}>
                <Icon name="download" size={13} /><input class="env-url" value={app()} onInput={(e) => setApp(e.currentTarget.value)} placeholder={t('env.app_ph')} aria-label={t('env.app_ph')} spellcheck={false} />
                <button class="btn btn-glass" type="submit" disabled={!app().trim() || !usableFolderId() || !!busy()}>{t('cust.install')}</button>
              </form>
            </Show>
            <Show when={extras(env()).exec}>
              <form class="env-row" onSubmit={(e) => { e.preventDefault(); ejecutar() }}>
                <Icon name="terminal" size={13} /><input class="env-url mono" value={cmd()} onInput={(e) => setCmd(e.currentTarget.value)} placeholder={t('env.cmd_ph')} aria-label={t('env.cmd_ph')} spellcheck={false} />
                <button class="btn btn-glass" type="submit" disabled={!splitArgs(cmd())?.length || !!busy()}>{busy() === 'exec' ? <span class="spin" /> : t('cli.run')}</button>
              </form>
              <Show when={out()}><pre class="env-out" aria-live="polite">{out().output || ''}{out().timeout ? '\n[timeout]' : `\n[${out().exit_code}]`}</pre></Show>
            </Show>
          </div>
        </Show>
      </Show>
      <EnvProfiles />
    </section>
  )
}
