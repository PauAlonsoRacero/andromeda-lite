/**
 * CcAdvancedPanel.jsx — Ajustes › Experimentos › «Avanzado» (I1, 7-dic): reúne los paneles de Claude Code que solo tenían API.
 * Ganchos (CC-02) y precedencia (CC-31): solo lectura. Recetas (CC-06): aprobar/revocar lo que la persona ve (no concede permisos).
 * Subagentes (CC-05), auditoría de instrucciones (CC-08) y datos locales (CC-25): solo lectura (la purga y «aplicar» siguen siendo
 * acciones explícitas que NO se ofrecen aquí). Textos con `tp` (diccionario `pmn` bajo demanda).
 */
import { createSignal, createResource, Show, For, lazy } from 'solid-js'
import axios from 'axios'
import { tp } from '../services/pmnText.js'
import { codeCfg } from '../stores/agent.js'

const HooksPanel = lazy(() => import('./HooksPanel.jsx'))
const ConfigPrecedence = lazy(() => import('./ConfigPrecedence.jsx'))

const get = async (url, params) => { try { return (await axios.get(url, { params })).data } catch { return null } }

function Sec(p) {
  return <details class="ah-card ccx-sec"><summary class="ccx-sum">{p.title}</summary><div class="disclosure-grid"><div><div class="ccx-body">{p.children}</div></div></div></details>
}

function Recipes(p) {
  const [d, { refetch }] = createResource(() => p.folderId, (f) => get('/api/cc/recipes', { folder_id: f }))
  const act = async (verb, r) => {
    try { await axios.post(`/api/cc/recipes/${verb}`, { folder_id: p.folderId, name: r.name, fingerprint: r.fingerprint }) } catch { /* el servidor decide (409) */ }
    refetch()
  }
  return (
    <Show when={d()?.recipes?.length} fallback={<p class="muted">{tp('pmn.adv_none')}</p>}>
      <For each={d().recipes}>{(r) => (
        <div class="ccx-row">
          <code>/{r.name}</code><span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title={r.command}>{r.command}</span>
          <span class="muted">{r.status}</span>
          <Show when={r.status !== 'approved'} fallback={<button class="btn btn-glass btn-xs" onClick={() => act('revoke', r)}>{tp('pmn.adv_revoke')}</button>}>
            <button class="btn btn-glass btn-xs" onClick={() => act('approve', r)}>{tp('pmn.adv_approve')}</button>
          </Show>
        </div>)}</For>
    </Show>
  )
}

function Subagents(p) {
  const [d] = createResource(() => p.folderId || '', (f) => get('/api/cc/subagents', f ? { folder_id: f } : {}))
  return (
    <Show when={d()?.profiles?.length} fallback={<p class="muted">{tp('pmn.adv_none')}</p>}>
      <For each={d().profiles}>{(s) => <div class="ccx-item"><code>{s.name}</code> <span class="muted">{s.source || ''} {s.role || ''}</span></div>}</For>
      <Show when={d().errors?.length}><p class="muted">{d().errors.length} {tp('pmn.adv_errors')}</p></Show>
    </Show>
  )
}

function Audit(p) {
  const [d] = createResource(() => p.folderId, (f) => (f ? get('/api/cc/instruction-audit', { folder_id: f }) : null))
  return (
    <Show when={d()} fallback={<p class="muted">{tp('pmn.adv_need_folder')}</p>}>
      <pre style="white-space:pre-wrap;max-height:220px;overflow:auto;font-size:var(--fs-xs)">{JSON.stringify(d().instructions?.findings || d().instructions || {}, null, 1).slice(0, 3000)}</pre>
    </Show>
  )
}

function LocalData(p) {
  const [d, { refetch }] = createResource(() => p.folderId, async (f) => { try { return (await axios.post('/api/cc/local-data/plan', { folder_id: f })).data } catch { return null } })
  return (
    <Show when={d()} fallback={<p class="muted">{tp('pmn.adv_need_folder')}</p>}>
      <pre style="white-space:pre-wrap;max-height:220px;overflow:auto;font-size:var(--fs-xs)">{JSON.stringify(d(), null, 1).slice(0, 3000)}</pre>
      <button class="btn btn-glass btn-xs" onClick={() => refetch()} aria-label={tp('pmn.cp_refresh')} title={tp('pmn.cp_refresh')}>↻</button>
    </Show>
  )
}

export default function CcAdvancedPanel() {
  const [folderId] = createSignal(codeCfg()?.folderId || '')
  return (
    <div class="panel-page" style="max-width:760px">
      <Sec title={tp('pmn.adv_hooks')}><HooksPanel /></Sec>
      <Sec title={tp('pmn.adv_prec')}><ConfigPrecedence folderId={folderId()} /></Sec>
      <Sec title={tp('pmn.adv_recipes')}><Show when={folderId()} fallback={<p class="muted">{tp('pmn.adv_need_folder')}</p>}><Recipes folderId={folderId()} /></Show></Sec>
      <Sec title={tp('pmn.adv_subagents')}><Subagents folderId={folderId()} /></Sec>
      <Sec title={tp('pmn.adv_audit')}><Audit folderId={folderId()} /></Sec>
      <Sec title={tp('pmn.adv_local')}><LocalData folderId={folderId()} /></Sec>
    </div>
  )
}
