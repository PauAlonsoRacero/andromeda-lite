/**
 * PromptCatalog.jsx — Biblioteca de prompts: los prefabricados y los propios, en una sola lista.
 *
 * Se usa en el chat (dentro de PromptLibrary) y en Configuración. Portada por categorías con unos pocos de cada una;
 * al elegir categoría o buscar, la lista completa. Pulsar un prompt lo lleva al compositor; los [corchetes] marcan lo
 * que hay que rellenar. Los propios viven en el backend (/api/chat/prompts).
 * props: onUse(texto), title (opcional), autofocus.
 */
import { createSignal, createMemo, createEffect, on, onCleanup, onMount, For, Show } from 'solid-js'
import axios from 'axios'
import { catalogFor } from '../data/promptCatalog.js'
import { t, lang } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { toast } from './Toaster.jsx'
import Icon from './Icon.jsx'
import '../styles/prompts.css'

const MINE = '\u0000mine'
const PREVIEW = 4      // cuántos enseña cada categoría en la portada

export default function PromptCatalog(props) {
  const [q, setQ] = createSignal('')
  const [cat, setCat] = createSignal('')
  const [mine, setMine] = createSignal([])
  const [saved, setSaved] = createSignal('')
  const [form, setForm] = createSignal(null)      // { title, content } mientras se escribe uno nuevo
  const [busy, setBusy] = createSignal(false)
  let timer, tabs
  onCleanup(() => clearTimeout(timer))

  // Catálogo en el idioma de la interfaz; cambia solo si se cambia el idioma.
  const catalogo = createMemo(() => catalogFor(lang()))
  createEffect(on(lang, () => setCat(''), { defer: true }))   // las categorías cambian de nombre con el idioma
  const query = () => q().trim().toLowerCase()
  const hit = (p) => !query() || p.title.toLowerCase().includes(query()) || p.body.toLowerCase().includes(query())
  const own = () => mine().map(p => ({ id: p.id, title: p.title || p.content.slice(0, 40), body: p.content })).filter(hit)
  const lista = createMemo(() => catalogo().prompts.filter(p => (!cat() || p.cat === cat()) && hit(p)))
  const portada = () => !cat() && !query()

  async function load() {
    try { setMine((await axios.get('/api/chat/prompts')).data.prompts || []) } catch { /* sin biblioteca propia, el catálogo sigue usable */ }
  }
  onMount(load)
  async function store(title, content, tags) {
    try { await axios.post('/api/chat/prompts', { title, content, tags }); await load(); return true }
    catch (e) { toast.error(errorMessage(e)); return false }
  }
  async function guardar(p) {
    if (await store(p.title, p.body, [p.cat])) { setSaved(p.title); clearTimeout(timer); timer = setTimeout(() => setSaved(''), 2000) }
  }
  async function crear(e) {
    e.preventDefault()
    const f = form()
    if (!f?.content.trim() || busy()) return
    setBusy(true)
    if (await store(f.title.trim() || f.content.trim().slice(0, 40), f.content, [])) setForm(null)
    setBusy(false)
  }
  async function borrar(id) {
    try { await axios.delete(`/api/chat/prompts/${id}`); setMine(mine().filter(p => p.id !== id)) } catch (e) { toast.error(errorMessage(e)) }
  }
  function usar(p) {
    if (p.id) axios.post(`/api/chat/prompts/${p.id}/use`).catch(() => {})
    props.onUse?.(p.body)
  }
  function elegir(c) {
    setCat(c); setForm(null)
    queueMicrotask(() => tabs?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest', inline: 'center' }))
  }
  const TABS = () => ['', MINE, ...catalogo().categories]
  function onTabKey(e) {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
    if (!step) return
    e.preventDefault()
    const all = TABS()
    elegir(all[(all.indexOf(cat()) + step + all.length) % all.length])
    queueMicrotask(() => tabs?.querySelector('[aria-selected=true]')?.focus({ preventScroll: true }))
  }

  const Fila = (r) => (
    <div class="plib-item">
      <button class="plib-use" onClick={() => usar(r.p)} title={t('pcat.use')}>
        <span class="plib-name">{r.p.title}</span>
        <span class="plib-body">{r.p.body}</span>
      </button>
      <Show when={r.p.id} fallback={
        <button class="mac-iconbtn plib-act" classList={{ done: saved() === r.p.title }} aria-label={saved() === r.p.title ? t('pcat.saved') : t('pcat.save')}
          title={saved() === r.p.title ? t('pcat.saved') : t('pcat.save')} onClick={() => guardar(r.p)}>
          <Show when={saved() === r.p.title} fallback={<Icon name="plus" size={16} />}><Icon name="check" size={16} /></Show>
        </button>}>
        <button class="mac-iconbtn plib-act" aria-label={t('pl.delete')} title={t('pl.delete')} onClick={() => borrar(r.p.id)}><Icon name="trash" size={15} /></button>
      </Show>
    </div>
  )

  return (
    <div class="plib">
      <Show when={props.title}><h2 class="plib-title">{props.title}</h2></Show>
      <div class="plib-search">
        <Icon name="search" size={16} />
        <input type="search" placeholder={t('pcat.search')} value={q()} aria-label={t('pcat.search')}
          ref={el => props.autofocus && queueMicrotask(() => el.focus({ preventScroll: true }))} onInput={e => setQ(e.currentTarget.value)} />
      </div>
      <div class="plib-tabs" role="tablist" aria-label={t('pcat.title')} ref={tabs} onKeyDown={onTabKey}>
        <For each={TABS()}>{(c) => (
          <button role="tab" aria-selected={cat() === c} tabindex={cat() === c ? 0 : -1} onClick={() => elegir(c)}>
            {c === '' ? t('pcat.all') : c === MINE ? t('pcat.mine') : c}</button>
        )}</For>
      </div>

      <div class="plib-list">
        <Show when={cat() === MINE}>
          <Show when={form()} fallback={<button class="mac-btn plib-new" onClick={() => setForm({ title: '', content: '' })}><Icon name="plus" size={14} />{t('pl.new')}</button>}>
            <form class="plib-form" onSubmit={crear}>
              <input class="g-input" aria-label={t('pl.ph_title')} placeholder={t('pl.ph_title')} value={form().title} onInput={e => setForm({ ...form(), title: e.currentTarget.value })} />
              <textarea class="g-input" rows={4} aria-label={t('pl.ph_write')} placeholder={t('pl.ph_write')} value={form().content}
                ref={el => queueMicrotask(() => el.focus())} onInput={e => setForm({ ...form(), content: e.currentTarget.value })} />
              <div class="plib-form-act">
                <button type="button" class="mac-btn" onClick={() => setForm(null)}>{t('btn.cancel')}</button>
                <button class="mac-btn primary" disabled={busy() || !form().content.trim()}>{t('common.save')}</button>
              </div>
            </form>
          </Show>
          <Show when={own().length} fallback={<div class="plib-empty">{t(query() ? 'pcat.none' : 'pl.empty')}</div>}>
            <div class="plib-grid"><For each={own()}>{(p) => <Fila p={p} />}</For></div>
          </Show>
        </Show>

        <Show when={portada()}>
          <For each={catalogo().categories}>{(c) => {
            const items = () => catalogo().prompts.filter(p => p.cat === c)
            return (
              <section class="plib-sec">
                <header><h3>{c}</h3><Show when={items().length > PREVIEW}><button onClick={() => elegir(c)}>{t('pcat.see_all')}</button></Show></header>
                <div class="plib-grid"><For each={items().slice(0, PREVIEW)}>{(p) => <Fila p={p} />}</For></div>
              </section>
            )
          }}</For>
        </Show>

        <Show when={!portada() && cat() !== MINE}>
          <Show when={!cat() && own().length}>
            <section class="plib-sec"><header><h3>{t('pcat.mine')}</h3></header>
              <div class="plib-grid"><For each={own()}>{(p) => <Fila p={p} />}</For></div></section>
          </Show>
          <Show when={lista().length} fallback={<Show when={cat() || !own().length}><div class="plib-empty">{t('pcat.none')}</div></Show>}>
            <div class="plib-grid"><For each={lista()}>{(p) => <Fila p={p} />}</For></div>
          </Show>
        </Show>
      </div>
    </div>
  )
}
