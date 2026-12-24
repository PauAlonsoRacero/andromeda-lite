import { ask } from '../services/dialog.js'
/**
 * ArtifactStudio.jsx — «Estudio»: carcasa común (galería, versiones, conflictos) que abre el ENTORNO PROPIO de cada tipo
 * (UX-011). Lote UI-C: el entorno abierto ocupa todo el panel con el marco de Claude (barra superior, chat, lienzo). Los tipos, sus mosaicos, layouts y formatos salen de `artifacts/registry.js`; cada entorno vive en
 * `artifacts/<tipo>/` y se carga bajo demanda. Todo cambio es un parche con revisión base; si hay conflicto se ofrece elegir.
 */
import { createSignal, createResource, createEffect, onCleanup, For, Show, lazy, Suspense } from 'solid-js'
import { Dynamic } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { api, parchar, createQueue, baseFor, soloValores } from '../services/artifactfw.js'
import { ARTIFACT_TYPES, artifactType, layoutOf } from '../artifacts/registry.js'
import EnvLayout from '../artifacts/shared/EnvLayout.jsx'
import { emitRevision } from '../artifacts/shared/artcollab.js'
import { copyTitle } from '../services/artifactshell.js'
import Icon from './Icon.jsx'
import { ta } from '../artifacts/shared/art2Text.js'
import { pendingCreate, takePendingCreate, setEnvOpen } from '../stores/artifactCreate.js'

// Un componente perezoso por tipo, creado una sola vez (no en cada render).
const ENVS = Object.fromEntries(ARTIFACT_TYPES.map(ty => [ty.id, lazy(ty.load)]))

function Conflicto(p) {
  return (
    <div class="studio-conflict" role="alert">
      <b>{t('studio.conflict')}</b> <span>{p.paths?.join(', ')}</span>
      <button class="btn btn-glass" onClick={() => p.onPick('mine')}>{t('studio.keep_mine')}</button>
      <button class="btn btn-glass" onClick={() => p.onPick('theirs')}>{t('studio.keep_theirs')}</button>
    </div>
  )
}

export default function ArtifactStudio(props) {
  const [list, { refetch }] = createResource(() => api('').then(d => d.artifacts || []).catch(() => []))
  const [cur, setCur] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [conflict, setConflict] = createSignal(null)
  const [hist, setHist] = createSignal(null)
  const [saving, setSaving] = createSignal(false)
  createEffect(() => setEnvOpen(!!cur()))
  onCleanup(() => setEnvOpen(false))

  let opening = 0
  const abrir = async (id) => {
    const ticket = ++opening
    try {
      const art = await api(`/${id}`)
      if (ticket !== opening) return
      propias.clear()
      setCur(art); setErr(''); setConflict(null); setHist(null)
    } catch (e) { if (ticket === opening) setErr(e.message) }
  }
  createEffect(() => {
    const id = props.openId
    if (id) { props.onOpened?.(); abrir(id) }
  })
  let creating = false
  const crear = async (type, template, content, title) => {
    if (creating) return
    creating = true
    try {
      const a = await api('', { body: { type, title: title || t(`studio.type_${type}`), template, ...(content ? { content } : {}) } })
      refetch(); await abrir(a.id)
    } catch (e) { setErr(e.message) } finally { creating = false }
  }
  // «Crear» desde Artefactos o desde el «+» del chat: crea y abre el entorno del tipo (la petición se consume una vez).
  createEffect(() => { if (pendingCreate()) { const q = takePendingCreate(); if (q) crear(q.type, q.template) } })
  /** Un guardado que contesta tarde no devuelve a la pantalla el artefacto anterior ni una revisión vieja. */
  const guardado = (r) => { if (r?.id === cur()?.id && r.revision >= cur().revision) setCur({ ...cur(), ...r }) }
  const cola = createQueue()
  const propias = new Map()
  let pendientes = 0
  const enCola = async (fn) => {
    pendientes++; setSaving(true)
    try { return await cola.run(fn) } catch (e) { setErr(e.message); return false } finally { if (!--pendientes) setSaving(false) }
  }
  /** Envía un parche (en orden, uno cada vez); actualiza la copia local con la respuesta o muestra el conflicto. → true si se guardó. */
  const aplicar = (ops, opts = {}) => {
    const a = cur(); if (!a) return Promise.resolve(false)
    return enCola(async () => {
      if (cur()?.id !== a.id) return false
      const r = await parchar(a.id, opts.base ?? baseFor(a.revision, cur().revision, propias), ops, opts)
      if (r.conflict) { if (cur()?.id === a.id) setConflict({ id: r.conflict.conflict, paths: r.conflict.paths }); return false }
      if (cur()?.id !== a.id) return true
      if (opts.actor === 'agent') emitRevision(r, 'agent')              // el lienzo resalta lo que cambió y ofrece deshacerlo
      else { propias.set(r.revision, soloValores(ops)); if (r.revision > cur().revision) setCur({ ...cur(), ...r }) }
      setErr('')
      return true
    })
  }
  /** Guarda ya lo que se esté escribiendo (texto del documento, campo con el foco) antes de deshacer o de aplicar una propuesta. */
  const vaciar = async () => {
    const el = document.activeElement
    if (el?.matches?.('input, textarea') && el.closest('.ax-canvas')) el.blur()
    const wait = []
    window.dispatchEvent(new CustomEvent('andromeda:art-flush', { detail: { wait } }))
    await Promise.all(wait)
    await cola.idle()
  }
  const paso = async (dir) => {
    const id = cur()?.id; if (!id) return
    await vaciar()
    await enCola(async () => {
      if (cur()?.id !== id) return
      const r = await api(`/${id}/${dir}`, { body: { base_revision: cur().revision } })
      if (r.conflict) { if (r.conflict.current) emitRevision(r.conflict.current, 'agent'); setErr(ta('art2.step_stale')); return }
      emitRevision(r, 'user'); setErr('')
    })
  }
  const aplicarPropuesta = async (ops, base) => { await vaciar(); return aplicar(ops, { actor: 'agent', base }) }
  const resolver = async (choice) => {
    const c = conflict(); if (!c) return
    try { await api(`/${cur().id}/resolve`, { body: { conflict: c.id, choice } }); setConflict(null); await abrir(cur().id) } catch (e) { setErr(e.message) }
  }
  const verHistorial = async () => { if (hist()) { setHist(null); return } try { setHist((await api(`/${cur().id}/history`)).history) } catch (e) { setErr(e.message) } }
  const restaurar = async (rev) => { try { await api(`/${cur().id}/restore`, { body: { revision: rev } }); await abrir(cur().id) } catch (e) { setErr(e.message) } }
  // Menú del título: renombrar (POST /title), duplicar (crear con el mismo contenido), borrar (POST /delete → papelera).
  const renombrar = async (title) => { try { const r = await api(`/${cur().id}/title`, { body: { title } }); setCur({ ...cur(), ...r }); refetch() } catch (e) { setErr(e.message) } }
  const duplicar = () => { const a = cur(); crear(a.type, null, a.content, copyTitle(a.title, t('uic.copy'), (list() || []).map((x) => x.title))) }
  const borrar = async () => {
    if (!await ask(t('art.confirm_delete').replace('{f}', cur().title))) return
    try { await api(`/${cur().id}/delete`, { body: {} }); setCur(null); refetch() } catch (e) { setErr(e.message) }
  }
  // ART2-007: el agente (o un «Deshacer») guardó una revisión nueva del artefacto abierto: el lienzo se actualiza sin salir del entorno.
  const onRevision = (e) => { const d = e.detail; if (d?.art && cur() && d.id === cur().id && d.art.revision > cur().revision) setCur({ ...cur(), ...d.art }) }
  const onOpen = (e) => { if (e.detail?.id) { refetch(); abrir(e.detail.id) } }              // «Empezar desde un archivo» importó un artefacto nuevo
  window.addEventListener('andromeda:art-open', onOpen)
  window.addEventListener('andromeda:art-revision', onRevision)
  onCleanup(() => { window.removeEventListener('andromeda:art-revision', onRevision); window.removeEventListener('andromeda:art-open', onOpen) })
  // ART2-017 selector de plantillas (catálogo de solo lectura: incluye las extra y las del proyecto).
  const [tpls] = createResource(() => fetch('/api/art2/templates').then(r => (r.ok ? r.json() : { templates: [] })).then(d => d.templates || []).catch(() => []))
  const [tplSel, setTplSel] = createSignal('')
  const crearDePlantilla = async () => {
    const [type, id] = tplSel().split('::'); if (!type || !id) return
    try {
      const r = await fetch('/api/art2/templates/instantiate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ type, template: id }) })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`)
      await refetch(); await abrir(d.id)
    } catch (e) { setErr(e.message) }
  }
  const cerrar = () => { opening++; setCur(null); setHist(null); setConflict(null); if (props.onClose) props.onClose(); else refetch() }

  return (
    <div class="studio" data-testid="studio">
      <Show when={err()}><div class="studio-err" role="alert">{err()}<button class="ax-ib xs" aria-label={t('uic.close')} onClick={() => setErr('')}><Icon name="close" size={12} /></button></div></Show>
      <Show when={!cur()} fallback={
        <Show when={artifactType(cur().type)} fallback={<p class="section-sub" role="alert">{t('ux.layout.unknown_type')}</p>}>
          <EnvLayout a={cur()} layout={layoutOf(cur().type)}
            status={saving() ? t('create.saving') : t('create.saved')}
            onRename={renombrar} onDuplicate={duplicar} onDelete={borrar} onHistory={verHistorial} onClose={cerrar} onStep={paso} onProposal={aplicarPropuesta}
            aside={<>
              <Show when={conflict()}><Conflicto paths={conflict().paths} onPick={resolver} /></Show>
              <Show when={hist()}>
                <ul class="studio-hist" aria-label={t('studio.history')}>
                  <For each={hist()}>{(h) => <li><span>#{h.revision} · {h.actor} · {h.ts || ''}</span><Show when={cur().type === 'docs' && h.revision < cur().revision}><a class="ax-btn" href={`/api/studio/${cur().id}/redline?base=${h.revision}`} download>{ta('st.x_redline')}</a></Show><button class="ax-btn" onClick={() => restaurar(h.revision)}>{t('studio.restore')}</button></li>}</For>
                </ul>
              </Show>
            </>}>
            <Suspense fallback={<p class="ax-loading">{t('ux.layout.loading')}</p>}>
              <Dynamic component={ENVS[cur().type]} a={cur()} aplicar={aplicar} onSaved={guardado} onRename={renombrar} onConflict={setConflict} onErr={setErr} onStep={paso} />
            </Suspense>
          </EnvLayout>
        </Show>
      }>
        <p class="section-sub">{t('studio.sub')}</p>
        <div class="art-tiles">
          <For each={ARTIFACT_TYPES}>{(ty) => (
            <div class="sheet-card art-tile" data-type={ty.id} data-layout={ty.layout} style={{ '--tile-color': ty.color }}>
              <b><Icon name={ty.icon} size={16} /> {t(ty.labelKey)} <Show when={ty.beta}><span class="art-beta">{t('ux.layout.beta')}</span></Show></b>
              <span class="art-tile-desc">{t(`studio.desc_${ty.id}`)}</span>
              <div class="sheet-actions">
                <For each={ty.templates}>{(tp) => <button class="btn btn-glass" data-template={tp} onClick={() => crear(ty.id, tp)}>{t(`studio.tpl_${ty.id}_${tp}`)}</button>}</For>
              </div>
            </div>
          )}</For>
        </div>
        <Show when={(tpls() || []).length}>
          <div class="sheet-actions studio-gap" data-testid="tpl-picker">
            <select aria-label={ta('art2.tpl_pick')} value={tplSel()} onChange={(e) => setTplSel(e.currentTarget.value)}>
              <option value="">{ta('art2.tpl_pick')}</option>
              <For each={tpls()}>{(x) => <option value={`${x.type}::${x.id}`}>{`${artifactType(x.type) ? t(artifactType(x.type).labelKey) : x.type} · ${x.name}`}</option>}</For>
            </select>
            <button class="btn btn-glass" disabled={!tplSel()} onClick={crearDePlantilla}>{ta('art2.tpl_make')}</button>
          </div>
        </Show>
        <h4 class="section-title studio-gap">{t('studio.mine')}</h4>
        <Show when={(list() || []).length} fallback={<p class="section-sub">{t('studio.empty')}</p>}>
          <ul class="studio-list"><For each={list()}>{(a) => (
            <li><button class="studio-item" onClick={() => abrir(a.id)}>
              <Icon name={artifactType(a.type)?.icon || 'file'} size={16} />
              <span class="studio-item-t">{a.title}</span>
              <small>{artifactType(a.type) ? t(artifactType(a.type).labelKey) : a.type} · #{a.revision}</small>
            </button></li>
          )}</For></ul>
        </Show>
      </Show>
    </div>
  )
}
