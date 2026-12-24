/** MemoryExtras.jsx — Ajustes → Memoria → «Memoria ampliada» (lote P5a, carga diferida).
 * NEW-11 propuestas de la revisión periódica · NEW-65 sembrar la memoria (revisable y revertible) · NEW-36 wiki nocturna
 * (consentimiento, fuentes, publicar/corregir) · NEW-32 clientes MCP (token una vez, revocar) · NEW-53 perfiles de agente
 * (crear, elegir por proyecto) · NEW-45 convenciones de otros agentes (detectar, ver diff, importar, quitar).
 * Nada se aplica sin una acción explícita; todos los textos con t() y errores por error_key. */
import { createSignal, onMount, For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { MemoryModeChip } from './MemoryScope.jsx'

const J = { 'Content-Type': 'application/json' }
async function call(u, method = 'GET', body) {
  try {
    const r = await fetch(u, { method, headers: J, body: body === undefined ? undefined : JSON.stringify(body) })
    const d = await r.json().catch(() => ({}))
    return { ok: r.ok, d }
  } catch { return { ok: false, d: {} } }
}
const ST_OK = new Set(['ready', 'paused', 'waiting_idle', 'waiting_window', 'unchanged', 'backoff', 'running', 'unavailable'])   // estados de consolidation_job.describe
const lines = (s) => s.split('\n').map((x) => x.trim()).filter(Boolean)
const projects = () => { try { return JSON.parse(localStorage.getItem('andromeda_projects') || '[]') } catch { return [] } }

export default function MemoryExtras() {
  const [err, setErr] = createSignal('')
  const fail = (d) => setErr(d?.error_key ? t(d.error_key) : t('p5.error'))
  const go = async (u, m, b, after) => { const { ok, d } = await call(u, m, b); if (!ok) { fail(d); return null } setErr(''); if (after) await after(); return d }

  // NEW-11
  const [rev, setRev] = createSignal({ proposals: [], config: {}, status: null })
  const loadRev = async () => { const { d } = await call('/api/memory-review'); setRev({ proposals: d.proposals || [], config: d.config || {}, status: d.status || null }) }
  // PMN-002: «Revisar ahora» (mismas restricciones que la revisión automática; el servidor decide) y cancelar
  const [runMsg, setRunMsg] = createSignal('')
  const [rulesOnly, setRulesOnly] = createSignal(false)
  const runNow = async () => {
    setRunMsg('')
    const { ok, d } = await call('/api/memory-review/run', 'POST', { use_model: !rulesOnly() })
    setRunMsg(t(ok && d.status ? `p5.run_${d.status}` : 'p5.error'))
    await loadRev()
  }
  const cancelRun = async () => { await call('/api/memory-review/run/cancel', 'POST'); await loadRev() }
  const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString() : '')
  // NEW-65
  const [paths, setPaths] = createSignal('')
  const [seed, setSeed] = createSignal(null)
  const [pick, setPick] = createSignal({})
  // NEW-36
  const [wcfg, setWcfg] = createSignal({ consent: false, sources: [] })
  const [wsrc, setWsrc] = createSignal('')
  const [pages, setPages] = createSignal([])
  const [editing, setEditing] = createSignal(null)
  const loadWiki = async () => {
    const [c, p] = await Promise.all([call('/api/wiki/config'), call('/api/wiki/pages')])
    setWcfg(c.d); setWsrc((c.d.sources || []).map((s) => (s.kind === 'chat' ? `chat:${s.ref}` : s.ref)).join('\n')); setPages(p.d.pages || [])
  }
  const saveWiki = (extra) => go('/api/wiki/config', 'PUT', {
    sources: lines(wsrc()).map((x) => (x.startsWith('chat:') ? { kind: 'chat', ref: x.slice(5) } : { kind: 'file', ref: x })), ...extra,
  }, loadWiki)
  // NEW-32
  const [clients, setClients] = createSignal([])
  const [cf, setCf] = createSignal({ name: '', projects: '', include_global: false, can_propose: false })
  const [token, setToken] = createSignal('')
  const loadClients = async () => setClients((await call('/api/memory-mcp/clients')).d.clients || [])
  // NEW-53
  const [personas, setPersonas] = createSignal({ personas: [], bindings: {} })
  const [pf, setPf] = createSignal({ name: '', instructions: '', tools: '' })
  const loadPersonas = async () => setPersonas((await call('/api/personas')).d)
  // NEW-45
  const [prj, setPrj] = createSignal(projects()[0]?.id || '')
  const [folder, setFolder] = createSignal('')
  const [conv, setConv] = createSignal({ found: [], imports: [] })
  const [pv, setPv] = createSignal(null)
  const loadConv = async () => { if (!prj()) return; const q = folder() ? `?folder=${encodeURIComponent(folder())}` : ''; const r = await go(`/api/conventions/${prj()}${q}`); if (r) setConv(r) }

  onMount(() => { loadRev(); loadWiki(); loadClients(); loadPersonas() })
  const set = (sig, get, k) => (e) => sig({ ...get(), [k]: e.currentTarget.type === 'checkbox' ? e.currentTarget.checked : e.currentTarget.value })

  return (
    <div class="memx" data-testid="memory-extras">
      <MemoryModeChip />
      <Show when={err()}><p role="alert" class="section-sub">{err()}</p></Show>

      <h4 class="section-title">{t('p5.review')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.review_desc')}</p>
        <Show when={rev().status}>{(st) => (
          <div class="memf-item" data-testid="review-status" aria-live="polite">
            <span class="memf-item-name"><b>{t('p5.st_title')}:</b> {t(`p5.st_${ST_OK.has(st().state) ? st().state : 'ready'}`)}
              <Show when={st().next_eligible}> · {t('p5.next_at')}: {when(st().next_eligible)}</Show>
              · {t('p5.last_ok')}: {st().last_success ? when(st().last_success) : t('p5.last_none')}</span>
            <Show when={st().last_result}>{(lr) => (
              <span class="section-sub">{t('p5.rules_label')}: {lr().deterministic.duplicados} {t('p5.dups')}, {lr().deterministic.caducados} {t('p5.expired')} · {t('p5.model_label')}: {lr().model.propuestas}</span>
            )}</Show>
          </div>
        )}</Show>
        <div class="memf-item">
          <button class="btn btn-glass" disabled={rev().status?.state === 'running'} onClick={runNow}>{t('p5.run_now')}</button>
          <Show when={rev().status?.state === 'running'}><button class="btn btn-glass" onClick={cancelRun}>{t('p5.cancel')}</button></Show>
          <label><input type="checkbox" checked={rulesOnly()} onChange={(e) => setRulesOnly(e.currentTarget.checked)} /> {t('p5.run_rules')}</label>
          <Show when={runMsg()}><span role="status" class="section-sub">{runMsg()}</span></Show>
        </div>
        <label><input type="checkbox" checked={rev().config.enabled === false} onChange={(e) => go('/api/memory-review/config', 'PUT', { enabled: !e.currentTarget.checked }, loadRev)} /> {t('p5.paused')}</label>
        <Show when={rev().proposals.length} fallback={<p class="memf-empty">{t('p5.none')}</p>}>
          <For each={rev().proposals}>{(p) => (
            <div class="memf-item"><span class="memf-item-name">{p.before} → {p.after}</span>
              <button class="btn btn-glass" onClick={() => go(`/api/memory-review/${p.id}/apply`, 'POST', undefined, loadRev)}>{t('p5.apply')}</button>
              <button class="btn btn-glass" onClick={() => go(`/api/memory-review/${p.id}/reject`, 'POST', undefined, loadRev)}>{t('p5.reject')}</button></div>
          )}</For>
        </Show>
      </div>

      <h4 class="section-title">{t('p5.seed')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.seed_desc')}</p>
        <textarea class="g-input" rows="2" aria-label={t('p5.paths')} placeholder={t('p5.paths')} value={paths()} onInput={(e) => setPaths(e.currentTarget.value)} />
        <button class="btn btn-glass" disabled={!lines(paths()).length} onClick={async () => { const d = await go('/api/memory-seed/scan', 'POST', { paths: lines(paths()) }); if (d) { setSeed(d); setPick({}) } }}>{t('p5.scan')}</button>
        <Show when={seed()}>
          <For each={seed().proposals}>{(p) => (
            <label class="memf-item"><input type="checkbox" checked={!!pick()[p.id]} onChange={(e) => setPick({ ...pick(), [p.id]: e.currentTarget.checked })} />
              <span class="memf-item-name">{p.text}</span><span class="memf-item-date">{p.source} · {p.date}</span></label>
          )}</For>
          <Show when={seed().ignored.length}><p class="section-sub">{t('p5.ignored')}: {seed().ignored.length}</p></Show>
          <button class="btn btn-glass" onClick={() => go(`/api/memory-seed/${seed().id}/accept`, 'POST', { proposals: Object.keys(pick()).filter((k) => pick()[k]) })}>{t('p5.accept')}</button>
          <button class="btn btn-glass" onClick={async () => { if (await go(`/api/memory-seed/${seed().id}`, 'DELETE')) setSeed(null) }}>{t('p5.undo')}</button>
        </Show>
      </div>

      <h4 class="section-title">{t('p5.wiki')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.wiki_desc')}</p>
        <label><input type="checkbox" checked={!!wcfg().consent} onChange={(e) => saveWiki({ consent: e.currentTarget.checked })} /> {t('p5.consent')}</label>
        <textarea class="g-input" rows="2" aria-label={t('p5.sources')} placeholder={t('p5.sources')} value={wsrc()} onInput={(e) => setWsrc(e.currentTarget.value)} onBlur={() => saveWiki({})} />
        <button class="btn btn-glass" disabled={!wcfg().consent} onClick={() => go('/api/wiki/build', 'POST', undefined, loadWiki)}>{t('p5.build')}</button>
        <For each={pages().filter((p) => p.status !== 'invalid' && p.status !== 'rejected')}>{(p) => (
          <div class="memf-item"><span class="memf-item-name">{p.title}</span><span class="memf-item-date">{p.status}</span>
            <Show when={p.draft}><button class="btn btn-glass" onClick={() => go(`/api/wiki/pages/${p.id}/approve`, 'POST', undefined, loadWiki)}>{t('p5.approve')}</button></Show>
            <button class="btn btn-glass" onClick={() => setEditing({ id: p.id, body: p.body || p.draft?.body || '' })}>{t('p5.edit')}</button></div>
        )}</For>
        <Show when={editing()}>
          <textarea class="g-input" rows="5" aria-label={t('p5.edit')} value={editing().body} onInput={(e) => setEditing({ ...editing(), body: e.currentTarget.value })} />
          <button class="btn btn-glass" onClick={async () => { if (await go(`/api/wiki/pages/${editing().id}`, 'PUT', { body: editing().body }, loadWiki)) setEditing(null) }}>{t('p5.save')}</button>
        </Show>
      </div>

      <h4 class="section-title">{t('p5.mcp')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.mcp_desc')}</p>
        <input class="input" aria-label={t('p5.name')} placeholder={t('p5.name')} value={cf().name} onInput={set(setCf, cf, 'name')} />
        <input class="input" aria-label={t('p5.projects')} placeholder={t('p5.projects')} value={cf().projects} onInput={set(setCf, cf, 'projects')} />
        <label><input type="checkbox" checked={cf().include_global} onChange={set(setCf, cf, 'include_global')} /> {t('p5.global')}</label>
        <label><input type="checkbox" checked={cf().can_propose} onChange={set(setCf, cf, 'can_propose')} /> {t('p5.propose')}</label>
        <button class="btn btn-glass" disabled={!cf().name.trim()} onClick={async () => {
          const d = await go('/api/memory-mcp/clients', 'POST', { ...cf(), projects: cf().projects.split(',').map((x) => x.trim()).filter(Boolean) }, loadClients)
          if (d) setToken(d.token)
        }}>{t('p5.create')}</button>
        <Show when={token()}><p class="section-sub">{t('p5.token')}: <code>{token()}</code></p></Show>
        <For each={clients().filter((c) => !c.revoked)}>{(c) => (
          <div class="memf-item"><span class="memf-item-name">{c.name}</span><span class="memf-item-date">{(c.projects || []).join(', ')}</span>
            <button class="btn btn-glass" onClick={() => go(`/api/memory-mcp/clients/${c.id}`, 'DELETE', undefined, loadClients)}>{t('p5.revoke')}</button></div>
        )}</For>
      </div>

      <h4 class="section-title">{t('p5.personas')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.personas_desc')}</p>
        <input class="input" aria-label={t('p5.name')} placeholder={t('p5.name')} value={pf().name} onInput={set(setPf, pf, 'name')} />
        <textarea class="g-input" rows="2" aria-label={t('p5.instructions')} placeholder={t('p5.instructions')} value={pf().instructions} onInput={set(setPf, pf, 'instructions')} />
        <input class="input" aria-label={t('p5.tools')} placeholder={t('p5.tools')} value={pf().tools} onInput={set(setPf, pf, 'tools')} />
        <button class="btn btn-glass" disabled={!pf().name.trim()} onClick={() => {
          const tl = pf().tools.split(',').map((x) => x.trim()).filter(Boolean)
          go('/api/personas', 'POST', { name: pf().name, instructions: pf().instructions, tools: tl.length ? tl : null }, loadPersonas)
        }}>{t('p5.create')}</button>
        <Show when={prj()}>
          <label>{t('p5.for_project')}{' '}
            <select class="input" value={personas().bindings?.[`project:${prj()}`]?.id || ''} onChange={(e) => go('/api/personas/bind', 'PUT', { kind: 'project', ref: prj(), persona: e.currentTarget.value || null }, loadPersonas)}>
              <option value="">{t('p5.none_sel')}</option>
              <For each={personas().personas || []}>{(p) => <option value={p.id}>{p.name} v{p.version}</option>}</For>
            </select></label>
        </Show>
      </div>

      <h4 class="section-title">{t('p5.conv')}</h4>
      <div class="sheet-card">
        <p class="section-sub">{t('p5.conv_desc')}</p>
        <select class="input" aria-label={t('p5.project')} value={prj()} onChange={(e) => { setPrj(e.currentTarget.value); setPv(null) }}>
          <For each={projects()}>{(p) => <option value={p.id}>{p.name}</option>}</For>
        </select>
        <input class="input" aria-label={t('p5.folder')} placeholder={t('p5.folder')} value={folder()} onInput={(e) => setFolder(e.currentTarget.value)} />
        <button class="btn btn-glass" disabled={!prj()} onClick={loadConv}>{t('p5.detect')}</button>
        <For each={conv().found}>{(f) => (
          <div class="memf-item"><span class="memf-item-name">{f.name}</span><span class="memf-item-date">{f.tool}</span>
            <button class="btn btn-glass" onClick={async () => { const d = await go(`/api/conventions/${prj()}/preview`, 'POST', { source: f.source, folder: folder() || null }); if (d) setPv(d) }}>{t('p5.preview')}</button></div>
        )}</For>
        <Show when={pv()}>
          <pre>{pv().diff}</pre>
          <Show when={pv().ignored.length}><p class="section-sub">{t('p5.ignored')}: {pv().ignored.map((i) => i.line).join(' · ')}</p></Show>
          <button class="btn btn-glass" onClick={async () => { if (await go(`/api/conventions/${prj()}`, 'POST', { source: pv().source, folder: folder() || null, fingerprint: pv().fingerprint }, loadConv)) setPv(null) }}>{t('p5.import')}</button>
        </Show>
        <For each={conv().imports}>{(i) => (
          <div class="memf-item"><span class="memf-item-name">{i.name}</span>
            <button class="btn btn-glass" onClick={() => go(`/api/conventions/${prj()}/${i.id}`, 'DELETE', undefined, loadConv)}>{t('p5.remove')}</button></div>
        )}</For>
      </div>
    </div>
  )
}
