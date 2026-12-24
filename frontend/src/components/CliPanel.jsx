import { ask } from '../services/dialog.js'
/**
 * CliPanel.jsx — Ajustes → Conectores → CLI. Herramientas de línea de comandos con perfil (config/cli_profiles), el sandbox
 * que las encierra (Seatbelt en macOS, bubblewrap en Linux), su prueba real y un campo para probar un comando.
 * El agente usa el mismo motor (herramienta «cli»): DENY nunca; solo lectura sin preguntar; el resto, con confirmación.
 * Misma composición que MCPPanel: cabecera, cifras y fichas plegables (ConnectorTile).
 */
import { createSignal, onMount, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { toast } from './Toaster.jsx'
import BrandIcon from './BrandIcon.jsx'
import ConnectorTile from './ConnectorTile.jsx'

export default function CliPanel() {
  // Señal y no createResource: un recurso pendiente suspende la ventana de Ajustes y la devuelve al principio
  const [data, setData] = createSignal(null)
  const [phase, setPhase] = createSignal('')
  const [st, setSt] = createSignal(null)
  const [stBusy, setStBusy] = createSignal(false)
  const [cmd, setCmd] = createSignal('')
  const [out, setOut] = createSignal(null)
  const [running, setRunning] = createSignal(false)

  async function load() {
    try { setData((await axios.get('/api/mcp/cli')).data); return true } catch { setData(d => d || { profiles: [] }); return false }
  }
  onMount(load)
  async function refresh() { setPhase('pending'); setPhase(await load() ? 'ok' : 'error') }
  async function selftest() {
    setStBusy(true)
    try { setSt((await axios.get('/api/mcp/cli/selftest')).data) } catch (e) { setSt({ ok: false, detail: errorMessage(e) }) } finally { setStBusy(false) }
  }
  async function run(approved = false) {
    if (!cmd().trim()) return
    setRunning(true); setOut(null)
    try { setOut((await axios.post('/api/mcp/cli/run', { command: cmd(), approved })).data) }
    catch (e) {
      const d = e?.response?.data
      if (d?.status === 'ask' && !approved) {
        if (await ask(t('cli.confirm').replace('{cmd}', cmd()).replace('{why}', d.reason || ''))) return run(true)
        setOut({ ...d, output: t('cli.cancelled') })
      } else setOut(d || { status: 'error', reason: errorMessage(e) })
    } finally { setRunning(false) }
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast.success(t('dg.copied')) } catch { toast.error(t('dg.copy_error')) }
  }
  const profiles = () => data()?.profiles || []
  const installed = () => profiles().filter(p => p.installed).length
  const sandbox = () => data()?.sandbox === 'seatbelt' ? 'Seatbelt' : data()?.sandbox === 'bwrap' ? 'bubblewrap' : t('cli.none')

  return (
    <div class="panel-page cli-panel">
      <div class="panel-page-header">
        <div>
          <div class="panel-page-title">{t('cli.title')}</div>
          <div class="panel-page-sub">{t('cli.sub')}</div>
        </div>
        <button class="btn btn-glass" disabled={stBusy()} onClick={selftest}>{stBusy() ? <span class="spin" /> : t('cli.selftest')}</button>
        <button class="btn btn-glass mcp-reload" aria-label={t('cli.refresh')} title={t('cli.refresh')} data-state={phase()} disabled={phase() === 'pending'} onClick={refresh}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d={phase() === 'ok' ? 'M4 12l5 5L20 6' : 'M21 4v6h-6 M21 10a9 9 0 1 0 0 5'} />
          </svg>
        </button>
      </div>

      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">{t('cli.profiles')}</div><div class="kpi-val">{profiles().length}</div></div>
        <div class="kpi-card"><div class="kpi-label">{t('cli.installed')}</div><div class="kpi-val">{installed()}</div></div>
        <div class="kpi-card"><div class="kpi-label">{t('cli.sandbox')}</div><div class="kpi-val">{data() ? sandbox() : '…'}</div></div>
      </div>
      <Show when={data()?.note}><div class="cli-note" role="note">{data().note}</div></Show>
      <Show when={st()}>
        <div class={`banner banner-${st().ok ? 'ok' : 'error'}`} role="status">
          <span>{st().ok ? '✓ ' + t('cli.selftest_ok') : (st().detail || t('cli.selftest_bad'))}
            <Show when={st().checks}><small class="cli-checks">{Object.entries(st().checks).filter(([k]) => !k.endsWith('_error')).map(([k, v]) => `${v ? '✓' : '✗'} ${t('cli.ck_' + k)}`).join(' · ')}</small></Show></span>
        </div>
      </Show>

      <Show when={data()} fallback={<div data-mcp-ui="loading"><span class="spin" /></div>}>
        <div class="mcp-tiles"><For each={profiles()}>{(p) => (
          <ConnectorTile id={p.id} icon={<BrandIcon id={p.id} name={p.id} />} name={p.label}
            state={p.installed ? 'online' : ''} stateLabel={t(p.installed ? 'cust.cli_installed' : 'cust.cli_missing')}>
            <div data-mcp-ui="heading">
              <span data-mcp-ui={p.installed ? 'badge-ok' : 'badge'}>{t(p.installed ? 'cust.cli_installed' : 'cust.cli_missing')}</span>
              <Show when={p.readonly}><span data-mcp-ui="badge">{t('cust.cli_readonly')}</span></Show>
              <span data-mcp-ui="badge">{p.network ? t('cli.net_on') : t('cli.net_off')}</span>
            </div>
            <div data-mcp-ui="subtitle">{p.description}</div>
            <div data-mcp-ui="command">
              <code data-mcp-ui="command-text">{p.installed ? p.path : p.install}</code>
              <Show when={!p.installed}><button aria-label={t('emb.copy')} title={t('emb.copy')} onClick={() => copy(p.install)} data-mcp-ui="copy">⎘</button></Show>
            </div>
            <div data-mcp-ui="hint">{t('cli.rules').replace('{a}', p.allow).replace('{d}', p.deny)}
              <Show when={(p.creds || []).length}> · {t('cli.creds').replace('{c}', p.creds.map(c => '~/' + c).join(', '))}</Show></div>
          </ConnectorTile>
        )}</For></div>
      </Show>

      <div class="cli-try-box">
        <label for="cli-try-cmd">{t('cli.try')}</label>
        <div class="cli-try">
          <input id="cli-try-cmd" class="cli-input" placeholder="gh pr list" value={cmd()} onInput={(e) => setCmd(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') run() }} />
          <button class="btn btn-glass" disabled={running() || !cmd().trim() || data()?.execution !== 'enabled'} onClick={() => run()}>{running() ? <span class="spin" /> : t('cli.run')}</button>
        </div>
        <Show when={out()}>
          <div class="cli-out-head">{out().status} · {out().reason}{out().code != null ? ` · ${t('cli.exit')} ${out().code}` : ''}</div>
          <Show when={out().output}><pre class="pd-pre cli-out">{out().output}</pre></Show>
        </Show>
      </div>
    </div>
  )
}
