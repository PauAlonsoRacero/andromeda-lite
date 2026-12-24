/**
 * DataEnv.jsx — Panel de datos: abajo, la fuente (archivo local del proyecto) y «Añadir gráfico»; arriba, actualizar. Las preguntas («¿…?»)
 * se escriben en «Pregunta a Andromeda» y las contesta una consulta de solo lectura. Tarjetas por widget con su gráfico
 * (barras, líneas, tarta: el mismo ChartBlock del chat), tabla o cifra, y su consulta SQL visible y editable (solo SELECT).
 * La lógica pura está en ./datamodel.js. No importa componentes de otros tipos; lo común está en ../shared/.
 */
import { createSignal, createEffect, For, Show, on, onCleanup } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { api } from '../../services/artifactfw.js'
import { WIDGET_KINDS, sourceOk, newWidget, opSource, opAddWidget, opRemoveWidget, opWidget, widgetChart, widgetStat } from './datamodel.js'
import { Dock, ViewTools, IconBtn, Popover, useEnv } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import { chartOk } from '../../services/artifactshell.js'
import ChartBlock from '../../components/ChartBlock.jsx'
import Icon from '../../components/Icon.jsx'
import { ta } from '../shared/art2Text.js'
import DataProfile from './DataProfile.jsx'
import { widgetBadge } from './provenance.js'
import { askData, askWidget } from '../shared/envutils.js'
import { forcedModel } from '../../stores/activeModel.js'

export default function DataEnv(p) {
  const [res, setRes] = createSignal({ updated_at: null, widgets: [] })
  /** Colores del tema del panel: los mismos con los que sale al exportar la página. */
  const paint = () => {
    const th = p.a.content.theme
    if (!th?.system) return undefined
    return { background: th.background, color: th.text, '--text-1': th.text, '--text-2': th.muted, '--text-3': th.muted, '--surface-1': th.surface, '--env-paper': th.background, '--ch-0': th.primary, '--ch-1': th.accent }
  }
  const [busy, setBusy] = createSignal(false)
  const [src, setSrc] = createSignal(p.a.content.source || '')
  const widgets = () => p.a.content.widgets || []
  // 15-dic: preguntar a los datos en lenguaje natural (el servidor genera un SELECT, lo ejecuta en solo lectura y responde)
  const [resp, setResp] = createSignal(null)          // null | {busy} | {error} | {question, sql, columns, rows, answer}
  const preguntar = async (q) => {
    setResp({ busy: true })
    try { setResp(await askData(p.a.id, q, { model: forcedModel() || '' })) } catch (e) { setResp({ error: String(e?.message || 'error') }) }
  }
  const local = () => !!p.a.content.source && !String(p.a.content.source).startsWith('mcp:')
  const env = useEnv()
  env.setAnswerer((text) => {
    if (!local() || resp()?.busy || !text.endsWith('?') || text.length > 500) return false
    preguntar(text)
    return true
  })
  onCleanup(() => env.setAnswerer(null))
  const comoWidget = async () => {
    const r = resp()
    if (r?.sql && (await run(opAddWidget(widgets(), askWidget(widgets(), r))))) setResp(null)
  }
  const [status, setStatus] = createSignal({ widgets: [] })      // ART2-024: estado, antigüedad y procedencia por widget (GET /api/art2/{id}/data/status)
  const loadStatus = async (id) => {
    try { const r = await fetch(`/api/art2/${encodeURIComponent(id)}/data/status`); if (r.ok) setStatus(await r.json()) } catch { /* sin estado: sin insignia */ }
  }
  const badgeOf = (w) => { const b = (status().widgets || []).find((x) => x.id === w.id); return b ? widgetBadge(b) : null }
  const refrescar = async () => {
    setBusy(true)
    try { setRes(await api(`/${p.a.id}/refresh`, { body: {} })); loadStatus(p.a.id) } catch (e) { p.onErr(e.message) } finally { setBusy(false) }
  }
  // Los resultados siguen a la fuente y a las consultas, las cambie quien las cambie. Al abrir vale lo guardado si está completo.
  const queries = () => JSON.stringify([p.a.id, p.a.content.source, widgets().map((w) => [w.id, w.sql])])
  createEffect(on(queries, async (_, before) => {
    const id = p.a.id
    if (!before || JSON.parse(before)[0] !== id) {
      setResp(null); setRes({ updated_at: null, widgets: [] }); setSrc(p.a.content.source || '')
      try { const d = await api(`/${id}/data`); if (p.a.id === id) setRes(d) } catch { /* sin resultados guardados */ }
      loadStatus(id)
      if (widgets().every((w) => resultOf(w))) return
    }
    setSrc(p.a.content.source || '')
    if (p.a.id === id && local() && widgets().length) refrescar()
  }))
  const run = async (ops) => { const l = (Array.isArray(ops) ? ops : [ops]).filter(Boolean); if (l.length) { await p.aplicar(l); return true } return false }
  const resultOf = (w) => res().widgets.find((r) => r.id === w.id)
  // 13-dic: elegir un archivo del equipo. Se copia a «datos/» del espacio de trabajo (los paneles solo leen archivos locales del proyecto) y pasa a ser la fuente.
  let fileInput
  const pickFile = () => fileInput?.click()
  const onFile = async (e) => {
    const f = e.currentTarget.files?.[0]; e.currentTarget.value = ''
    if (!f) return
    if (f.size > 20 * 1024 * 1024) { p.onErr(t('uic.file_too_big')); return }
    const name = f.name.normalize('NFKD').replace(/[^\w.-]+/g, '_').replace(/^_+/, '').slice(0, 80) || 'datos.csv'
    setBusy(true)
    try {
      // 13-dic (auditoría): nunca sobrescribe un archivo del usuario con el mismo nombre; prueba «nombre (2).csv», «nombre (3).csv»…
      const content = await f.text()
      const dot = name.lastIndexOf('.')
      const base = dot > 0 ? name.slice(0, dot) : name
      const ext = dot > 0 ? name.slice(dot) : ''
      let path = `datos/${name}`
      for (let i = 2; ; i++) {
        const r = await fetch('/api/files/write', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path, content, overwrite: false, to_utf8: true }) })
        if (r.ok) break
        const err = (await r.json().catch(() => ({}))).error || `HTTP ${r.status}`
        if (!/ya existe|already exists/i.test(err) || i > 50) throw new Error(err)
        path = `datos/${base}_${i}${ext}`
      }
      setSrc(path)
      await run(opSource(path))
    } catch (err) { p.onErr(err.message) } finally { setBusy(false) }
  }

  return (
    <div class="dash ax-stage" classList={{ themed: !!paint() }} style={paint()} data-testid="data-env">
      <input ref={fileInput} type="file" accept=".csv,.tsv,.txt,.json,.jsonl,.ndjson" style="display:none" onChange={onFile} />
      <ViewTools><Show when={widgets().length}>
        <IconBtn icon="refresh" label={busy() ? t('create.saving') : `${t('studio.refresh')} · ${res().updated_at ? `${t('studio.updated')}: ${res().updated_at}` : t('studio.never')}`} disabled={busy()} onClick={refrescar} />
      </Show></ViewTools>
      <Dock><Show when={p.a.content.source || widgets().length}>
          <Popover label={t('uic.source')} button={<><Icon name="folder" size={16} /><span class="ax-trunc">{p.a.content.source || t('uic.source')}</span></>}>
            {(close) => (
              <form class="ax-menu-form" onSubmit={async (e) => { e.preventDefault(); if (await run(opSource(src()))) close() }}>
                <button class="ax-btn" type="button" onClick={() => { close(); pickFile() }}>{t('uic.pick_file')}</button>
                <label>{t('uic.source')}<input value={src()} placeholder="datos/ventas.csv" onInput={(e) => setSrc(e.currentTarget.value)} /></label>
                <small>{t('uic.source_d')}</small>
                <button class="ax-btn" type="submit" disabled={!sourceOk(src())}>{t('studio.apply')}</button>
              </form>
            )}
          </Popover>
          <Show when={local() && widgets().length}><Popover label={ta('st.dt_profile')} button={<Icon name="info" size={16} />}>
            {() => <DataProfile source={p.a.content.source} sheet={p.a.content.sheet} />}
          </Popover></Show>
          <Popover label={t('uic.add_chart')} button={<><Icon name="plus" size={16} /><span>{t('uic.add_chart')}</span></>}>
            {(close) => <For each={WIDGET_KINDS}>{(k) => (
              <button role="menuitem" disabled={widgets().length >= 12 || !p.a.content.source} onClick={async () => { close(); await run(opAddWidget(widgets(), newWidget(widgets(), k))) }}>{t(`uic.w_${k}`)}</button>
            )}</For>}
          </Popover>
      </Show></Dock>
      <Show when={resp()}>
        <section class="dash-card wide art2-ask" role="status" data-testid="data-ask-out">
          <Show when={!resp().busy} fallback={<p class="ax-note">{ta('art2.util_busy')}</p>}>
            <Show when={!resp().error} fallback={<p class="ax-note" role="alert">{ta('art2.util_err')} {resp().error}</p>}>
              <p><b>{resp().question}</b></p>
              <p>{resp().answer}</p>
              <details class="dash-sql"><summary>{t('uic.sql')}</summary><div class="disclosure-grid"><div><pre>{resp().sql}</pre></div></div></details>
              <Show when={resp().columns?.length}>
                <div class="dash-table"><table class="studio-table"><thead><tr><For each={resp().columns}>{(c) => <th>{c}</th>}</For></tr></thead>
                  <tbody><For each={(resp().rows || []).slice(0, 20)}>{(row) => <tr><For each={row}>{(c) => <td>{String(c ?? '')}</td>}</For></tr>}</For></tbody></table></div>
              </Show>
              <div class="ax-chips"><button type="button" class="ax-chip" disabled={widgets().length >= 12} onClick={comoWidget}>{ta('data.ask_add')}</button></div>
            </Show>
          </Show>
          <button type="button" class="ax-ib xs" aria-label={t('uic.remove')} title={t('uic.remove')} onClick={() => setResp(null)}><Icon name="close" size={12} /></button>
        </section>
      </Show>
      <Show when={widgets().length} fallback={
        <Show when={p.a.content.source} fallback={<EmptyStart a={p.a} action={t('uic.pick_file')} onAction={pickFile} />}>
          <div class="data-start"><p class="ax-hint" data-testid="data-ready">{ta('gen.data_ready')}</p>
            <Show when={local()}><DataProfile source={p.a.content.source} sheet={p.a.content.sheet} onUse={(ws) => run([{ op: 'set', path: '/widgets', value: ws }])} /></Show></div>
        </Show>}>
        <div class="dash-grid">
          <For each={widgets()}>{(w, i) => {
            const r = () => resultOf(w)
            const spec = () => (r() ? widgetChart({ ...r(), kind: w.kind, title: '' }) : null)
            return (
              <section class="dash-card" title={badgeOf(w) && !badgeOf(w).warn ? `${ta(`data.state_${badgeOf(w).state}`)} · ${badgeOf(w).age} · ${badgeOf(w).source}` : undefined} classList={{ wide: w.kind === 'table' }} data-kind={w.kind}>
                <header class="dash-card-h">
                  <input class="dash-title" value={w.title || ''} placeholder={t(`uic.w_${w.kind}`)} aria-label={t('uic.w_title')}
                    onChange={(e) => run(opWidget(i(), 'title', e.currentTarget.value))} />
                  <select aria-label={t('uic.chart_kind')} value={w.kind} onChange={(e) => run(opWidget(i(), 'kind', e.currentTarget.value))}>
                    <For each={WIDGET_KINDS}>{(k) => <option value={k}>{t(`uic.w_${k}`)}</option>}</For>
                  </select>
                  <IconBtn icon="trash" class="xs" label={t('create.design.delete')} disabled={widgets().length <= 1} onClick={() => run(opRemoveWidget(widgets(), i()))} />
                </header>
                <Show when={badgeOf(w)?.warn && badgeOf(w)}>{(b) => (
                  <p class="ax-note" classList={{ warn: b().warn }} data-state={b().state} title={b().query}>
                    {ta(`data.state_${b().state}`)} · {b().age} · {b().source}<Show when={b().error}> · {b().error}</Show>
                  </p>)}</Show>
                <Show when={r()?.error}><p class="ax-note" role="alert">{r().error}</p></Show>
                <Show when={r() && !r().error}>
                  <Show when={w.kind === 'stat'}><p class="dash-stat"><b>{String(widgetStat(r())?.value ?? '—')}</b><small>{widgetStat(r())?.label}</small></p></Show>
                  <Show when={['bar', 'line', 'pie'].includes(w.kind)}>
                    <Show when={chartOk(spec())} fallback={<p class="ax-note">{t('uic.chart_empty')}</p>}><ChartBlock spec={spec()} /></Show>
                  </Show>
                  <Show when={w.kind === 'table' && r().columns?.length}>
                    <div class="dash-table"><table class="studio-table"><thead><tr><For each={r().columns}>{(c) => <th>{c}</th>}</For></tr></thead>
                      <tbody><For each={r().rows.slice(0, 50)}>{(row) => <tr><For each={row}>{(c) => <td>{String(c ?? '')}</td>}</For></tr>}</For></tbody></table></div>
                  </Show>
                </Show>
                <details class="dash-sql">
                  <summary>{t('uic.sql')}</summary><div class="disclosure-grid"><div>
                  <textarea rows="3" class="studio-sql" aria-label={t('uic.sql')} value={w.sql}
                    onChange={async (e) => { if (!await run(opWidget(i(), 'sql', e.currentTarget.value))) p.onErr(t('err.invalid_request')) }} />
                </div></div></details>
              </section>
            )
          }}</For>
        </div>
      </Show>
    </div>
  )
}
