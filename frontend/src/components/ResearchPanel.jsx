/**
 * ResearchPanel.jsx — «Investigar»: una pregunta, lo que se va haciendo y un informe en el que cada frase lleva a su pasaje. Mientras corre se le
 * puede decir por dónde seguir, darle archivos o limitarla a unos sitios. Cerrar el panel no la para. props: incognito().
 */
import { createEffect, createMemo, createResource, createSignal, For, on, onCleanup, Show } from 'solid-js'
import { t, lang } from '../stores/i18n.js'
import { forcedModel } from '../stores/activeModel.js'
import { openArtifact } from '../stores/artifactCreate.js'
import { closeResearch, lastRun, leave, researchOpen, run, watch } from '../stores/research.js'
import { asText, cancel, chips, forget, numbering, parseHosts, recent, resume, start, steer, stepLine, toDocument } from '../services/research.js'
import { openExternal } from '../services/openurl.js'
import { ta } from '../artifacts/shared/art2Text.js'
import { toast } from './Toaster.jsx'
import Icon from './Icon.jsx'
import './research.css'

const FLAG = 'andromeda_deep_research', ACCEPT = '.pdf,.docx,.xlsx,.pptx,.csv,.tsv,.txt,.md,.json,.html'
const read = (f) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok({ name: f.name, data: r.result }); r.onerror = () => no(r.error); r.readAsDataURL(f) })
const Btn = (p) => <button type="button" class="rs-ib" aria-label={p.label} title={p.label} disabled={p.disabled} onClick={p.onClick} data-testid={p.testid}><Icon name={p.icon} size={16} /></button>

/** La caja de escribir: lo mismo para preguntar que para redirigir. Archivos y sitios van con lo que se escribe. */
function Ask(p) {
  const [text, setText] = createSignal(''), [files, setFiles] = createSignal([]), [sites, setSites] = createSignal((p.hosts || []).join(', ')), [showSites, setShowSites] = createSignal(!!p.hosts?.length), [busy, setBusy] = createSignal(false)
  let input, area
  createEffect(on(() => (p.hosts || []).join(', '), (h) => { setSites(h); if (h) setShowSites(true) }, { defer: true }))
  const hostsChanged = () => showSites() && parseHosts(sites()).ok.join() !== (p.hosts || []).join()
  const ready = () => !busy() && (text().trim() || (p.steering && (files().length || hostsChanged())))
  const go = async (extra = {}) => {
    const { ok, bad } = parseHosts(showSites() ? sites() : '')
    if (bad.length) { p.onErr(ta('rs.bad_site', { site: bad[0] })); return }
    setBusy(true); p.onErr('')
    try {
      await p.send({ text: text().trim(), files: files(), ...(ok.join() !== (p.hosts || []).join() ? { hosts: ok } : {}), ...extra })
      setText(''); setFiles([]); area.style.height = ''
    } catch (e) { p.onErr(e.message) } finally { setBusy(false) }
  }
  const take = async (list) => { try { const got = await Promise.all([...list].slice(0, 10).map(read)); setFiles((f) => [...f, ...got].slice(0, 10)) } catch (e) { p.onErr(String(e.message || e)) } }
  return (
    <form class="rs-ask" onSubmit={(e) => { e.preventDefault(); if (ready()) go() }} onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); take(e.dataTransfer.files) }}>
      <Show when={files().length}><div class="rs-files"><For each={files()}>{(f) => <span><Icon name="file" size={12} />{f.name}<button type="button" aria-label={`${t('chat.remove')} ${f.name}`} onClick={() => setFiles((x) => x.filter((y) => y !== f))}><Icon name="close" size={10} /></button></span>}</For></div></Show>
      <textarea ref={area} rows="1" value={text()} placeholder={p.placeholder} aria-label={p.placeholder} maxLength="1200" data-testid="research-input"
        onInput={(e) => { setText(e.currentTarget.value); area.style.height = 'auto'; area.style.height = `${Math.min(area.scrollHeight, 160)}px` }}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (ready()) go() } }} />
      <Show when={showSites()}><input class="rs-sites" value={sites()} onInput={(e) => setSites(e.currentTarget.value)} placeholder={ta('rs.sites_ph')} aria-label={ta('rs.sites')} data-testid="research-sites" /></Show>
      <div class="rs-tools">
        <Btn icon="plus" label={ta('rs.attach')} onClick={() => input.click()} />
        <button type="button" class="rs-chip" classList={{ on: showSites() }} aria-pressed={showSites()} onClick={() => setShowSites(!showSites())} data-testid="research-sites-toggle"><Icon name="globe" size={13} />{ta('rs.sites')}</button>
        <Show when={p.running}><button type="button" class="rs-chip" disabled={busy()} onClick={() => go({ write: true })} data-testid="research-write">{ta('rs.write_now')}</button></Show>
        <button type="submit" class="rs-send" disabled={!ready()} aria-label={p.steering ? ta('rs.steer') : ta('rs.start')} title={p.steering ? ta('rs.steer') : ta('rs.start')} data-testid="research-send"><Icon name="move" size={16} /></button>
      </div>
      <input ref={input} type="file" hidden multiple accept={ACCEPT} onChange={(e) => { take(e.currentTarget.files); e.currentTarget.value = '' }} />
    </form>
  )
}

/** Una cita abierta: lo que dice la fuente, con la frase marcada, y el enlace al sitio exacto. */
function Passage(p) {
  const parts = () => { const i = p.c.quote ? p.c.passage.indexOf(p.c.quote) : -1; return i < 0 ? [p.c.passage, '', ''] : [p.c.passage.slice(0, i), p.c.quote, p.c.passage.slice(i + p.c.quote.length)] }
  return (
    <blockquote class="rs-pass" data-testid="research-passage">
      <p>{parts()[0]}<Show when={parts()[1]}><mark>{parts()[1]}</mark></Show>{parts()[2]}</p>
      <footer><span>{p.c.title}<Show when={p.c.host || p.c.place}> · {p.c.host || p.c.place}</Show></span><Show when={p.c.url}><button type="button" class="rs-link" onClick={() => openExternal(p.c.url)}>{ta('rs.see')}</button></Show></footer>
    </blockquote>
  )
}

/** Dónde empieza la última palabra: va pegada a sus citas para que el número no salte solo a la línea siguiente. */
const tail = (s) => s.lastIndexOf(' ') + 1
function Report(p) {
  const num = createMemo(() => numbering(p.v))
  const [open, setOpen] = createSignal('')
  return (
    <article class="rs-report" data-testid="research-report">
      <h2>{p.v.report.title}</h2>
      <For each={p.v.report.sections}>{(s, i) => <>
        <h3>{s.title}</h3>
        <For each={s.paragraphs}>{(par, j) => <>
          <p><For each={par}>{(f, k) => <>{f.text.slice(0, tail(f.text))}<span class="rs-nb">{f.text.slice(tail(f.text))}<For each={chips(f.cites, p.v, num())}>{(c) => { const id = `${i()}.${j()}.${k()}.${c.n}`; return <button type="button" class="rs-cite" classList={{ on: open() === id }} aria-expanded={open() === id} aria-label={ta('rs.cite', { n: c.n })} onClick={() => setOpen(open() === id ? '' : id)}>{c.n}</button> }}</For></span>{' '}</>}</For></p>
          <For each={par}>{(f, k) => <For each={chips(f.cites, p.v, num())}>{(c) => <Show when={open() === `${i()}.${j()}.${k()}.${c.n}`}><For each={c.refs}>{(r) => <Passage c={p.v.cites[r]} />}</For></Show>}</For>}</For>
        </>}</For>
        <Show when={i() === 0 && p.v.chart_svg}><figure class="rs-chart"><figcaption>{p.v.report.chart.title}</figcaption><img alt={p.v.report.chart.title} src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(p.v.chart_svg)}`} /></figure></Show>
      </>}</For>
    </article>
  )
}

const ICON = { done: 'check', dropped: 'close', pending: 'dot' }
export default function ResearchPanel(p) {
  const [err, setErr] = createSignal(''), [wide, setWide] = createSignal(false)
  const [info, { refetch }] = createResource(() => researchOpen(), () => recent().catch((e) => { setErr(e.message); return { enabled: false, runs: [] } }))
  const v = run, running = () => v()?.status === 'running'
  const said = (end) => { refetch(); if (!researchOpen() && end.report?.sections.length) toast.success(`${ta('rs.ready')}: ${end.question}`) }
  const see = (id) => { setErr(''); watch(id, said) }
  if (lastRun() && !run()) see(lastRun())
  const model = () => (forcedModel() ? { model: forcedModel() } : {})
  const priv = () => ({ incognito: !!p.incognito?.() })
  const begin = async ({ text, ...rest }) => { const r = await start({ question: text, lang: lang(), ...rest, ...model(), ...priv() }); see(r.id) }
  const turn = async (body) => { const id = v().id, live = running(); await steer(id, { ...body, ...model(), ...priv() }); if (!live) see(id) }
  const act = (fn) => async () => { setErr(''); try { await fn() } catch (e) { setErr(e.message) } }
  const enable = (value) => act(async () => {
    const r = await fetch(`/api/uistate/${FLAG}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value }) })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    await refetch()
  })
  const onKey = (e) => { if (e.key === 'Escape' && researchOpen() && !e.defaultPrevented) closeResearch() }
  document.addEventListener('keydown', onKey); onCleanup(() => document.removeEventListener('keydown', onKey))
  const doc = act(async () => { const d = await toDocument(v().id); closeResearch(); openArtifact(d.id) })
  const copy = act(async () => { await navigator.clipboard.writeText(asText(v())); toast.success(ta('rs.copied')) })
  const drop = (id) => act(async () => { await forget(id); if (v()?.id === id) leave(); await refetch() })
  return (
    <Show when={researchOpen()}>
      <aside class="rs-panel" classList={{ wide: wide() }} aria-label={ta('rs.title')} data-testid="research-panel">
        <header>
          <Show when={v()}><button type="button" class="rs-ib back" aria-label={ta('rs.new')} title={ta('rs.new')} onClick={() => { leave(); refetch() }}><Icon name="chevron" size={16} /></button></Show>
          <h1>{v()?.question || ta('rs.title')}</h1>
          <Show when={v() && !running() && v().report?.sections.length}><Btn icon="copy" label={ta('rs.copy')} onClick={copy} /><button type="button" class="rs-chip" onClick={doc} data-testid="research-doc">{ta('rs.doc')}</button></Show>
          <Btn icon={wide() ? 'shrink' : 'expand'} label={ta(wide() ? 'rs.narrow' : 'rs.wide')} onClick={() => setWide(!wide())} />
          <Btn icon="close" label={t('uic.close')} onClick={closeResearch} testid="research-close" />
        </header>
        <Show when={err()}><p class="rs-err" role="alert">{err()}</p></Show>
        <Show when={v()} fallback={<Show when={info()}>
          <Show when={info().enabled} fallback={<div class="rs-off"><p>{ta('rs.off')}</p><button type="button" class="rs-main" onClick={enable(true)} data-testid="research-enable">{ta('rs.enable')}</button></div>}>
            <div class="rs-body">
              <Show when={p.incognito?.()} fallback={<Show when={!info().offline} fallback={<p class="rs-note">{ta('rs.offline')}</p>}><Ask placeholder={ta('rs.ask_ph')} send={begin} onErr={setErr} /></Show>}><p class="rs-note">{ta('rs.incognito')}</p></Show>
              <Show when={info().runs.length}><ul class="rs-runs"><For each={info().runs}>{(r) => <li><button type="button" onClick={() => see(r.id)}><span>{r.question}</span><small>{ta(`rs.st_${r.status}`, { n: r.sources })}</small></button><Show when={r.status !== 'running'}><Btn icon="trash" label={ta('rs.forget')} onClick={drop(r.id)} /></Show></li>}</For></ul></Show>
              <button type="button" class="rs-link quiet" onClick={enable(false)}>{ta('rs.disable')}</button>
            </div>
          </Show></Show>}>
          <div class="rs-body" aria-busy={running()}>
            <div class="rs-now" role="status" classList={{ live: running() }}><i /><span>{stepLine(v(), ta)}</span>
              <Show when={running()} fallback={<Show when={['cancelled', 'failed'].includes(v().status)}><button type="button" class="rs-chip" onClick={act(async () => { const id = v().id; await resume(id, { ...model(), ...priv() }); see(id) })}>{ta('rs.resume')}</button></Show>}>
                <button type="button" class="rs-chip" onClick={act(() => cancel(v().id))} data-testid="research-stop">{ta('rs.stop')}</button></Show></div>
            <Show when={!running() && v().report?.sections.length === 0}><p class="rs-note">{ta('rs.nothing')}</p></Show>
            <Show when={v().steers.some((s) => s.kind !== 'write')}><ul class="rs-said"><For each={v().steers.filter((s) => s.kind !== 'write')}>{(s) => <li classList={{ wait: s.status === 'queued' }}>{s.kind === 'hosts' ? (s.text ? ta('rs.only', { sites: s.text }) : ta('rs.any')) : s.text}</li>}</For></ul></Show>
            <Show when={!running() && v().report?.sections.length}><Report v={v()} /></Show>
            <details class="rs-fold" open={running()}><summary>{ta('rs.tasks')}<small>{v().tasks.filter((x) => x.status === 'done').length}/{v().tasks.filter((x) => x.status !== 'dropped').length}</small></summary>
              <ul class="rs-tasks"><For each={v().tasks}>{(x) => <li data-s={x.status}><Show when={x.status !== 'running'} fallback={<i class="rs-spin" />}><Icon name={ICON[x.status]} size={13} /></Show>{x.q}</li>}</For></ul></details>
            <details class="rs-fold"><summary>{ta('rs.sources')}<small>{v().sources.filter((s) => s.used).length}</small></summary>
              <ul class="rs-src"><For each={v().sources}>{(s) => <li classList={{ out: !s.used }}><Show when={s.url} fallback={<span>{s.title}</span>}><button type="button" title={s.url} onClick={() => openExternal(s.url)}>{s.title}</button></Show><small>{[s.host, s.findings ? ta('rs.facts', { n: s.findings }) : ''].filter(Boolean).join(' · ')}</small></li>}</For></ul></details>
            <Show when={v().failures.length || v().dropped}><details class="rs-fold"><summary>{ta('rs.notes')}<small>{v().failures.length + (v().dropped ? 1 : 0)}</small></summary>
              <ul class="rs-src"><Show when={v().dropped}><li>{ta('rs.dropped', { n: v().dropped })}</li></Show><For each={v().failures}>{(f) => <li>{f}</li>}</For></ul></details></Show>
          </div>
          <Show when={!p.incognito?.()}><Ask steering running={running()} hosts={v().hosts} placeholder={ta(running() ? 'rs.steer_ph' : 'rs.more_ph')} send={turn} onErr={setErr} /></Show>
        </Show>
      </aside>
    </Show>
  )
}

