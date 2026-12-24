import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
/**
 * PluginDetail.jsx — ficha de un plugin, una skill o un conector, como en Claude (Personalizar → ficha):
 *   cabecera (icono, nombre, autor · versión · nº de skills) + botón Añadir/Quitar
 *   pestañas: Resumen · Contenido · Skills · Conectores (las de skill/conector muestran solo las que aplican)
 *   Resumen: descripción, categorías, «Disponible en» (selector de 3 estados Chat · Ambos · Code) y la tarjeta lateral
 *   «Conectores y herramientas».
 * props: kind ('plugin'|'skill'|'connector'), id, item (lo que ya se tenía de la lista), onBack(), onChanged()
 */
import { tp } from '../services/pmnText.js'
import { createSignal, createResource, createMemo, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { notifyChange } from '../stores/events.js'
import { errorMessage } from '../services/errors.js'
import { renderMarkdown } from '../services/markdown.js'
import MdHtml from './MdHtml.jsx'
import ModeToggle from './ModeToggle.jsx'

const Back = () => <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 8H3M7 4 3 8l4 4"/></svg>
const Folder = () => <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M1.8 4.2h4.4l1.4 1.5h6.6v7.1H1.8z"/></svg>
const Doc = () => <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M4 1.8h5.5L12.5 5v9.2H4z"/><path d="M6 7.5h4.5M6 10h4.5"/></svg>

/** Árbol de carpetas a partir de rutas «a/b/c.md». */
function buildTree(paths) {
  const root = { name: '', dirs: new Map(), files: [] }
  for (const p of paths || []) {
    const parts = p.split('/'); let n = root
    for (let i = 0; i < parts.length - 1; i++) {
      if (!n.dirs.has(parts[i])) n.dirs.set(parts[i], { name: parts[i], path: parts.slice(0, i + 1).join('/'), dirs: new Map(), files: [] })
      n = n.dirs.get(parts[i])
    }
    n.files.push({ name: parts[parts.length - 1], path: p })
  }
  return root
}

function TreeNode(props) {
  const [open, setOpen] = createSignal(props.depth < 1 || ['.claude-plugin', 'skills', 'commands'].includes(props.node.name))
  return (
    <>
      <Show when={props.node.name}>
        <button class="pd-tree-dir" style={`--d:${props.depth}`} aria-expanded={open()} onClick={() => setOpen(!open())}>
          <Folder /><span>{props.node.name}</span><span class="pd-chev" classList={{ open: open() }} aria-hidden="true">›</span>
        </button>
      </Show>
      <Show when={open() || !props.node.name}>
        <For each={[...props.node.dirs.values()]}>{(d) => <TreeNode node={d} depth={props.depth + (props.node.name ? 1 : 0)} sel={props.sel} onPick={props.onPick} />}</For>
        <For each={props.node.files}>{(f) => (
          <button class="pd-tree-file" classList={{ on: props.sel === f.path }} style={`--d:${props.depth + (props.node.name ? 1 : 0)}`} onClick={() => props.onPick(f.path)}>{f.name}</button>
        )}</For>
      </Show>
    </>
  )
}

export default function PluginDetail(props) {
  const [tab, setTab] = createSignal('overview')
  const [busy, setBusy] = createSignal(false)
  const kind = () => props.kind

  const [data, { mutate }] = createResource(async () => {
    try {
      if (kind() === 'plugin') return (await axios.get(`/api/plugins/${encodeURIComponent(props.id)}`)).data
      if (kind() === 'skill') {
        const d = (await axios.get(`/api/skills/${encodeURIComponent(props.id)}`)).data
        return { ...props.item, ...d, files: d.files || ['SKILL.md'], readme: d.body || '' }
      }
      return { ...props.item }
    } catch (e) { toast.error(errorMessage(e)); return props.item || {} }
  })
  const d = () => data() || props.item || {}

  // Contenido: archivo seleccionado (README por defecto)
  const [sel, setSel] = createSignal('')
  const [file, setFile] = createSignal(null)
  const [raw, setRaw] = createSignal(false)
  async function pick(path) {
    setSel(path); setFile(null)
    if (kind() !== 'plugin') { setFile({ path, content: d().readme || d().body || '' }); return }
    try { setFile((await axios.get(`/api/plugins/${encodeURIComponent(props.id)}/file`, { params: { path } })).data) }
    catch (e) { setFile({ path, content: errorMessage(e) }) }
  }
  const tree = createMemo(() => buildTree(d().files || []))
  const fileHtml = createMemo(() => {
    const f = file(); if (!f || f.binary) return ''
    return /\.md$/i.test(f.path) && !raw() ? renderMarkdown(f.content || '') : ''
  })

  const skills = () => d().skills_detail || []
  const conns = () => d().connectors_detail || (kind() === 'connector' ? [] : [])
  const nSkills = () => (d().skills || []).length + (d().commands || []).length
  const tabs = () => kind() === 'plugin'
    ? [{ id: 'overview', label: t('pd.overview') }, { id: 'contents', label: t('pd.contents'), n: (d().files || []).length },
       { id: 'skills', label: t('cust.tab_skills'), n: skills().length }, { id: 'connectors', label: t('cust.tab_connectors'), n: conns().length }]
    : kind() === 'skill'
      ? [{ id: 'overview', label: t('pd.overview') }, { id: 'contents', label: t('pd.contents'), n: (d().files || []).length }]
      : [{ id: 'overview', label: t('pd.overview') }]

  async function setPlugin(body) {
    setBusy(true)
    try {
      const url = `/api/plugins/${encodeURIComponent(props.id)}`
      let r
      try { r = (await axios.post(url, body)).data } catch (e) {
        if (e?.response?.status !== 409 || !await ask(t('err.plugin_quarantine'))) throw e
        r = (await axios.post(url, { ...body, approve_quarantine: true })).data      // SEC-10: cuarentena
      }
      mutate({ ...d(), enabled: r.enabled, active_modes: r.modes })       // sin recargar: recargar oscurecía toda la página
      props.onChanged?.(); notifyChange('skills')
    }
    catch (e) { toast.error(errorMessage(e)) } finally { setBusy(false) }
  }
  const modes = () => d().active_modes || d().modes || ['chat', 'code']
  const subtitle = () => [d().author || (kind() === 'skill' ? (d().plugin || 'Andromeda') : ''), d().version,
    kind() === 'plugin' ? t('pd.n_skills').replace('{n}', nSkills()) : '', kind() === 'skill' && d().verified ? t('pd.verified') : '', d().category_label || d().category].filter(Boolean).join(' · ')

  return (
    <div class="pd">
      <button class="pd-back" onClick={props.onBack}><Back />{props.backLabel || t('cust.title')}</button>

      <header class="pd-head">
        <span class="pd-ico" aria-hidden="true">{props.icon}</span>
        <div class="pd-titles">
          <h1 class="pd-name">{d().name || d().label || props.id}</h1>
          <div class="pd-sub">{subtitle()}</div>
        </div>
        <Show when={kind() === 'plugin'}>
          <button class="pd-add" classList={{ on: d().enabled }} disabled={busy()} onClick={() => setPlugin({ enabled: !d().enabled, modes: modes() })}>
            {busy() ? <span class="spin" style="width:12px;height:12px" /> : (d().enabled ? t('pd.remove') : t('pd.add'))}
          </button>
        </Show>
        <Show when={kind() === 'connector' && props.onToggle}>
          <button class="pd-add" classList={{ on: d().enabled }} disabled={busy()} onClick={() => props.onToggle()}>{d().enabled ? t('pd.remove') : t('pd.add')}</button>
        </Show>
      </header>

      <nav class="pd-tabs" role="tablist" aria-label={tp('pmn.tabs_plugin')}>
        <For each={tabs()}>{(x) => (
          <button id={`pd-tab-${x.id}`} aria-controls="pd-panel" role="tab" tabindex={tab() === x.id ? 0 : -1} aria-selected={tab() === x.id} classList={{ on: tab() === x.id }}
            onClick={() => { setTab(x.id); if (x.id === 'contents' && !sel()) pick((d().files || []).find(f => /^readme\.md$/i.test(f)) || (d().files || [])[0] || 'SKILL.md') }}>
            {x.label}<Show when={x.n != null}><span class="pd-n"> · {x.n}</span></Show>
          </button>
        )}</For>
      </nav>

      {/* ── Resumen ── */}
      <div role="tabpanel" id="pd-panel" aria-labelledby={`pd-tab-${tab()}`} tabindex="0">
      <Show when={tab() === 'overview'}>
        <div class="pd-overview">
          <div class="pd-main">
            <div class="pd-label">{t('pd.description')}</div>
            <p class="pd-desc">{d().description}</p>
            <Show when={(d().keywords || []).length || d().category_label}>
              <div class="pd-label">{t('pd.categories')}</div>
              <div class="pd-chips">
                <Show when={d().category_label}><span class="pd-chip">{d().category_label}</span></Show>
                <For each={(d().keywords || []).slice(0, 10)}>{(k) => <span class="pd-chip ghost">{k}</span>}</For>
              </div>
            </Show>
            <div class="pd-label">{t('pd.available_in')}</div>
            <Show when={kind() === 'plugin'} fallback={
              <div class="pd-modes-ro">
                <ModeToggle value={d().modes || ['chat', 'code']} disabled onChange={() => {}} />
                <span class="pd-hint">{kind() === 'connector' ? t('pd.conn_both') : (d().plugin ? t('pd.skill_from_plugin').replace('{p}', d().plugin) : t('pd.skill_modes_meta'))}</span>
              </div>}>
              <ModeToggle value={modes()} disabled={busy()} onChange={(m) => setPlugin({ modes: m })} />
              <Show when={!d().enabled}><span class="pd-hint">{t('pd.modes_saved_off')}</span></Show>
            </Show>
            <Show when={d().license || d().upstream}>
              <div class="pd-label">{t('pd.origin')}</div>
              <p class="pd-small">{[d().license, d().upstream].filter(Boolean).join(' · ')}</p>
            </Show>
          </div>
          <Show when={kind() === 'plugin' && conns().length}>
            <aside class="pd-side">
              <div class="pd-label">{t('pd.conn_tools')}</div>
              <div class="pd-side-note">{t('pd.sends_data')}</div>
              <For each={conns().slice(0, 40)}>{(c) => <div class="pd-side-row"><span class="pd-dot" aria-hidden="true">{(c.id || '?')[0].toUpperCase()}</span>{c.id}</div>}</For>
            </aside>
          </Show>
        </div>
      </Show>

      {/* ── Contenido ── */}
      <Show when={tab() === 'contents'}>
        <div class="pd-contents">
          <div class="pd-tree" role="tree"><TreeNode node={tree()} depth={0} sel={sel()} onPick={pick} /></div>
          <div class="pd-file">
            <div class="pd-file-head">
              <span class="pd-path">/{sel()}</span>
              <Show when={/\.md$/i.test(sel())}>
                <div class="pd-view" role="group">
                  <button classList={{ on: !raw() }} onClick={() => setRaw(false)} title={t('pd.preview')} aria-label={t('pd.preview')}>👁</button>
                  <button classList={{ on: raw() }} onClick={() => setRaw(true)} title={t('pd.source')} aria-label={t('pd.source')}>&lt;/&gt;</button>
                </div>
              </Show>
            </div>
            <Show when={file()} fallback={<div class="mac-empty"><div class="spin" style="width:20px;height:20px" /></div>}>
              <Show when={!file().binary} fallback={<div class="pd-small">{t('pd.binary')}</div>}>
                <Show when={fileHtml()} fallback={<pre class="pd-pre">{file().content}</pre>}><MdHtml class="md-content pd-md" html={fileHtml()} /></Show>
              </Show>
            </Show>
          </div>
        </div>
      </Show>

      {/* ── Skills ── */}
      <Show when={tab() === 'skills'}>
        <p class="pd-small">{t('pd.skills_hint')}</p>
        <div class="pd-list">
          <For each={skills()}>{(s) => (
            <div class="pd-row"><span class="pd-row-ico"><Doc /></span>
              <div class="pd-row-body"><div class="pd-row-name">/{s.id}{s.kind === 'command' ? <span class="pd-tag">{t('pd.command')}</span> : null}</div><div class="pd-row-desc">{s.description}</div></div>
            </div>
          )}</For>
        </div>
      </Show>

      {/* ── Conectores ── */}
      <Show when={tab() === 'connectors'}>
        <p class="pd-small">{t('pd.conn_hint')}</p>
        <div class="pd-list">
          <For each={conns()}>{(c) => (
            <div class="pd-row"><span class="pd-dot big" aria-hidden="true">{(c.id || '?')[0].toUpperCase()}</span>
              <div class="pd-row-body"><div class="pd-row-name">{c.id}</div><div class="pd-row-desc">{c.status === 'bloqueado' ? t('pd.blocked') : c.status === 'añadido' ? t('pd.added') : t('pd.not_added')}{c.url ? ` · ${c.url}` : ''}</div></div>
            </div>
          )}</For>
        </div>
      </Show>
      </div>
    </div>
  )
}
