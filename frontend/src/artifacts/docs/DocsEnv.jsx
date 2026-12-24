/**
 * DocsEnv.jsx — Documento: título grande y página editable en el centro. Abajo, estilo de párrafo, tabla, imagen, listas ▾, insertar ▾ y
 * tipos de letra; arriba, el índice. Vacío, una fila de muestras bajo el texto. Guardado automático como bloques versionados.
 * ART2-006: cada bloque lleva un id estable; el guardado manda el diff del usuario POR BLOQUE (borrar, mover, insertar, modificar) a
 * /api/art/{id}/blocks y los cambios remotos (el agente) se mezclan por id sin tocar el cursor ni lo que se está escribiendo.
 * ART2-009: la selección de texto se publica como referencia estructurada (bloque + rango) para «Editar con IA» y comentarios.
 * No importa componentes de otros tipos; lo común está en ../shared/.
 */
import { createSignal, createEffect, createMemo, on, onCleanup, onMount, For, Show } from 'solid-js'
import './document.css'
import { t, lang } from '../../stores/i18n.js'
import { esc as esc2, blocksToHtml, nodeToBlocks, tableHtml, stats, checklistHtml, outline, imageAssetName, imageHtml, BID_RE, themeStyle, TONES } from './docmodel.js'
import { diffBlocks, mergeRemote, planDomSync, assignIds, newBid, blockRef, snippetOf } from './blockops.js'
import { Dock, ViewTools, DockNote, PillSep, IconBtn, Popover } from '../shared/EnvLayout.jsx'
import EmptyStart from '../shared/EmptyStart.jsx'
import { untitled } from '../shared/cochatRuntime.js'
import { isEmpty } from '../shared/empty.js'
import { postBlocks, ensureBlockIds } from '../shared/artcollab.js'
import { setActiveSelection } from '../shared/selstate.js'
import { ta } from '../shared/art2Text.js'
import { chartUrl, slideUrl } from '../studio/studio.js'
import { openExternal } from '../../services/openurl.js'
import { matchEvent } from '../../services/keymap.js'
import Icon from '../../components/Icon.jsx'
import { sanitizeEditorHtml } from '../../services/markdown.js'

const ESTILOS = [['p', 'create.doc.normal'], ['h1', 'create.doc.h1'], ['h2', 'create.doc.h2'], ['h3', 'create.doc.h3']]
const IMG_MAX = 5 * 1024 * 1024
const esc = (s) => (globalThis.CSS?.escape ? CSS.escape(s) : String(s).replace(/"/g, '\\"'))

export default function DocsEnv(p) {
  let page, fileIn, timer
  const [estado, setEstado] = createSignal('saved')         // saved | dirty | saving
  const [cuenta, setCuenta] = createSignal(stats(p.a.content.blocks))
  const [aviso, setAviso] = createSignal('')
  const assetUrl = (name) => `/api/art/${p.a.id}/assets/${encodeURIComponent(name)}`
  const graph = (bid) => chartUrl(p.a.id, bid, p.a.revision)
  let guardado = JSON.stringify(p.a.content.blocks)          // modo antiguo (documento sin ids)
  let cargadoId = null
  // Modo por bloques: `base` = último estado del servidor que el editor conoce; `baseRev` = su revisión (la que se manda al guardar).
  let base = [], baseRev = p.a.revision, knownRev = p.a.revision, saving = false
  const idMode = () => base.length > 0 && base.every((b) => b.id)

  // El índice deriva del DOM actual, nunca duplica texto en el modelo.
  function refreshReferences() {
    const indices = page.querySelectorAll(':scope > [data-toc]')
    if (indices.length) {
      const headings = [...page.querySelectorAll(':scope > :is(h1,h2,h3)')]
      for (const index of indices) {
        const links = headings.map(h => {
          const link = document.createElement('button')
          link.type = 'button'
          link.textContent = h.textContent || t('uic.outline_empty')
          link.style.paddingInlineStart = (Number(h.tagName[1])-1) + 'em'
          link.onclick = () => {
            page.focus()
            getSelection().collapse(h, 0)
            h.scrollIntoView({block:'center'})
          }
          return link
        })
        index.replaceChildren(...(links.length ? links : [t('uic.outline_empty')]))
      }
    }
    for (const item of page.querySelectorAll('[data-note-number]')) delete item.dataset.noteNumber
    const sources = new Map(Array.from(page.children, el => [el.dataset.bid, el]))
    page.querySelectorAll(':scope > p[data-source]').forEach((note,i) => {
      const source = sources.get(note.dataset.source)
      note.dataset.number = String(i+1)
      if (source) source.dataset.noteNumber = [source.dataset.noteNumber,i+1].filter(Boolean).join(', ')
    })
  }
  function insertReference(type) {
    if (type === 'toc' && page.querySelector('[data-toc]')) {
      page.querySelector('[data-toc]').scrollIntoView({block:'center'})
      return
    }
    stamp()
    const anchor = blockOf(getSelection()?.anchorNode) || page.lastElementChild
    if (!anchor) return
    const block = type === 'toc' ? { type } : { type, source:anchor.dataset.bid, text:'[✱] ' }
    const tpl = document.createElement('template')
    tpl.innerHTML = sanitizeEditorHtml(blocksToHtml([block]))
    const el = tpl.content.firstElementChild
    if (type === 'toc') anchor.after(el)
    else {
      page.append(el)
      page.focus()
      getSelection().collapse(el, el.childNodes.length)
      el.scrollIntoView({block:'nearest'})
    }
    stamp()
    alEscribir()
  }

  const cargar = () => {
    if (!page) return
    page.innerHTML = sanitizeEditorHtml(blocksToHtml(p.a.content.blocks, { assetUrl, chartUrl: graph }))
    refreshReferences()
    guardado = JSON.stringify(p.a.content.blocks); cargadoId = p.a.id
    setCuenta(stats(p.a.content.blocks))
    base = p.a.content.blocks.every((b) => b.id) ? p.a.content.blocks : []
    baseRev = knownRev = p.a.revision
  }
  onMount(async () => {
    cargar()
    if (!idMode()) {                                          // documento antiguo: se le dan ids una vez (revisión «system»)
      const id = p.a.id
      try { const r = await ensureBlockIds(id); if (p.a.id === id && r && !r.conflict && r.revision) { p.onSaved?.({ ...p.a, ...r }); cargar() } } catch { /* sigue en modo antiguo */ }
    }
  })

  /** Da a cada bloque de primer nivel un data-bid válido y único (Enter y el pegado clonan atributos). */
  const stamp = () => {
    const used = new Set()
    for (const el of Array.from(page.children)) {
      let id = el.getAttribute('data-bid')
      if (!id || !BID_RE.test(id) || used.has(id)) { id = newBid(used); el.setAttribute('data-bid', id) }
      used.add(id)
    }
  }
  const domBlocks = () => { stamp(); return nodeToBlocks(page, base) }

  // ── Selección y cursor: se guardan por (id de bloque, desplazamiento de texto) para sobrevivir a que un bloque se reemplace ──
  const blockOf = (node) => { let n = node; while (n && n.parentNode !== page) n = n.parentNode; return n && n.nodeType === 1 ? n : null }
  const saveSel = () => {
    const s = globalThis.getSelection?.()
    if (!s || !s.rangeCount || !page.contains(s.anchorNode)) return null
    const blk = blockOf(s.anchorNode); if (!blk) return null
    const r = document.createRange(); r.selectNodeContents(blk); r.setEnd(s.anchorNode, s.anchorOffset)
    return { bid: blk.getAttribute('data-bid'), at: r.toString().length }
  }
  const restoreSel = (sv) => {
    if (!sv) return
    const blk = page.querySelector(`[data-bid="${esc(sv.bid)}"]`); if (!blk) return
    const w = document.createTreeWalker(blk, NodeFilter.SHOW_TEXT)
    let left = sv.at, n
    while ((n = w.nextNode())) { if (left <= n.textContent.length) { const r = document.createRange(); r.setStart(n, left); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return } left -= n.textContent.length }
  }
  /** Aplica al DOM solo lo que cambia (reemplazar/insertar/quitar elementos con id); el cursor de los demás bloques no se mueve. */
  const applyPlan = (steps) => {
    if (!steps.length) return
    const sv = saveSel()
    const make = (b) => { const tpl = document.createElement('template'); tpl.innerHTML = sanitizeEditorHtml(blocksToHtml([b], { assetUrl, chartUrl: graph })); return tpl.content.firstElementChild }
    for (const st of steps) {
      const el = page.querySelector(`[data-bid="${esc(st.id)}"]`)
      if (st.op === 'remove') el?.remove()
      else if (st.op === 'replace' && el) el.replaceWith(make(st.block))
      else if (st.op === 'insert') {
        const n = make(st.block); if (!n) continue
        const prev = st.after ? page.querySelector(`[data-bid="${esc(st.after)}"]`) : null
        if (prev) prev.after(n); else page.prepend(n)
      }
    }
    refreshReferences()
    restoreSel(sv)
  }

  /** Mezcla lo que dice el servidor (S) con lo que hay en el editor; la base absorbe los cambios remotos ya mostrados. */
  const syncFromServer = (S, sentBase) => {
    const local = domBlocks()
    const m = mergeRemote(sentBase, local, S.content.blocks)
    applyPlan(planDomSync(local, m.merged))
    base = m.base
    if (!m.conflicts.length) baseRev = S.revision
    knownRev = S.revision
    setCuenta(stats(m.merged))
    if (m.conflicts.length) setAviso(ta('art2.sr_conflict'))
  }

  // Un cambio que no hicimos nosotros (el agente, restaurar una versión) se mezcla por id; antes recargaba la página entera.
  createEffect(() => {
    const id = p.a.id, rev = p.a.revision, blocks = p.a.content.blocks
    if (!page) return
    if (id !== cargadoId) { cargar(); return }
    if (idMode()) {
      if (rev > knownRev && !saving && blocks.every((b) => b.id)) syncFromServer(p.a, base)
    } else if (JSON.stringify(blocks) !== guardado && estado() === 'saved') cargar()
  })

  const guardar = async () => {
    clearTimeout(timer)
    if (idMode()) {
      const local = domBlocks()
      setCuenta(stats(local))
      const ops = diffBlocks(base, local)
      if (!ops.length) { setEstado('saved'); return }
      setEstado('saving'); saving = true
      try {
        const id = p.a.id
        const r = await postBlocks(id, baseRev, ops, 'user', true)     // ART2-027: las ediciones de campo se agrupan en el historial
        if (p.a.id !== id) { setEstado('saved'); return }                  // ya hay otro documento abierto
        if (r.conflict) { p.onConflict?.({ id: r.conflict.conflict, paths: r.conflict.paths }); setAviso(ta('art2.sr_conflict')); setEstado('saved'); return }
        p.onSaved?.({ ...p.a, ...r })
        syncFromServer({ ...p.a, ...r }, local)
        setEstado('saved')
      } catch (e) { p.onErr?.(String(e.message || e)); setEstado('dirty') } finally { saving = false }
      return
    }
    const blocks = nodeToBlocks(page, p.a.content.blocks)       // documento antiguo: como siempre
    const json = JSON.stringify(blocks)
    setCuenta(stats(blocks))
    if (json === guardado) { setEstado('saved'); return }
    setEstado('saving')
    guardado = json
    await p.aplicar([{ op: 'set', path: '/blocks', value: blocks }], { coalesce: true })
    setEstado('saved')
  }
  const alEscribir = () => { refreshReferences(); setEstado('dirty'); clearTimeout(timer); timer = setTimeout(guardar, 900) }
  onCleanup(() => { clearTimeout(timer); if (estado() === 'dirty') guardar() })
  const onFlush = (e) => { if (estado() === 'dirty') e.detail?.wait?.push(guardar()) }
  onMount(() => { window.addEventListener('andromeda:art-flush', onFlush); onCleanup(() => window.removeEventListener('andromeda:art-flush', onFlush)) })

  // ART2-009: selección → referencia estructurada (bloque + rango si no hay formato en línea). No se borra al perder el foco: la columna la usa.
  const fonts = {system:'system-ui, sans-serif',Georgia:'Georgia, serif',Helvetica:'Helvetica, Arial, sans-serif',Palatino:'Palatino, serif',Verdana:'Verdana, sans-serif',Menlo:'Menlo, Consolas, monospace'}
  const [activeBlock,setActiveBlock] = createSignal('')
  const families = () => ({ headings:p.a.content.font_headings || 'system', body:p.a.content.font_body || 'system' })
  /** Manda la letra elegida a mano; si no, la del tema. */
  const face = (k) => fonts[p.a.content['font_' + k] || p.a.content.theme?.[k === 'body' ? 'font_body' : 'font_heading']] || fonts.system
  // Los gráficos los dibuja el servidor con el tema: al cambiar de estilo se vuelven a pedir.
  const palette = createMemo(() => JSON.stringify(p.a.content.theme || null))
  createEffect(on(palette, () => page?.querySelectorAll('.doc-chart').forEach((f) => { f.querySelector('img').src = graph(f.dataset.keep) }), { defer: true }))
  let fontQueue = Promise.resolve()
  const chooseFamily = name => {
    const id = p.a.id
    const keys = scope()==='all' ? ['body','headings'] : [scope()]
    fontQueue = fontQueue.then(async () => {
      if (p.a?.id !== id) return
      const ops = keys.filter(key=>families()[key]!==name).map(key=>({
        op: Object.hasOwn(p.a.content, 'font_'+key) ? 'set' : 'add', path:'/font_'+key, value:name,
      }))
      if (ops.length) await p.aplicar(ops)
    }).catch(e=>p.onErr?.(String(e.message || e)))
  }
  const [scope,setScope] = createSignal('all')
  const [search,setSearch] = createSignal('')
  const fontName = name => name==='system'?t('doc19.system'):name
  const filterFonts = group => Object.keys(fonts).filter(name=>Object.values(families()).includes(name)===(group==='used') && fontName(name).toLowerCase().includes(search().trim().toLowerCase()))
  const selected = family => scope()==='all' ? Object.values(families()).every(x=>x===family) : families()[scope()]===family
  const onSelect = () => {
    const s = globalThis.getSelection?.()
    if (s && page?.contains(s.anchorNode)) {
      const first=blockOf(s.anchorNode)
      setActiveBlock(first && first===blockOf(s.focusNode) ? first.tagName.toLowerCase() : '')
    }
    if (!s || s.isCollapsed || !page?.contains(s.anchorNode) || !idMode()) return
    const blk = blockOf(s.anchorNode)
    const id = blk?.getAttribute('data-bid')
    const model = base.find((b) => b.id === id)
    if (!model || blk.contains(s.focusNode) === false) return
    const r = s.getRangeAt(0)
    const pre = document.createRange(); pre.selectNodeContents(blk); pre.setEnd(r.startContainer, r.startOffset)
    const start = pre.toString().length
    setActiveSelection({ ref: blockRef(model, baseRev, { start, end: start + r.toString().length }), snippet: snippetOf({ text: r.toString() }) })
  }
  onMount(() => { document.addEventListener('selectionchange', onSelect); onCleanup(() => document.removeEventListener('selectionchange', onSelect)) })
  onCleanup(() => setActiveSelection(null))

  /** Las órdenes de formato son del propio WebKit; los botones no roban el foco (keepFocus) y se guarda enseguida. */
  const cmd = (name, value) => { page?.focus(); document.execCommand(name, false, value); alEscribir() }

  /** Imagen: se sube como asset del artefacto (PUT JSON base64) y se inserta como figura no editable. */
  const subirImagen = (file) => {
    if (!file) return
    const name = imageAssetName(file.name, p.a.assets)
    if (!name || file.size > IMG_MAX) { setAviso(t('create.design.image_too_big')); return }
    const r = new FileReader()
    r.onload = async () => {
      try {
        const data = String(r.result).split(',', 2)[1]
        const res = await fetch(`/api/art/${p.a.id}/assets/${encodeURIComponent(name)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data }) })
        if (!res.ok) throw new Error(String(res.status))
        setAviso('')
        p.onSaved?.({ ...p.a, assets: [...(p.a.assets || []), { name }] })
        cmd('insertHTML', imageHtml(assetUrl(name), name) + '<p><br></p>')
      } catch { setAviso(t('create.design.image_too_big')) }
    }
    r.readAsDataURL(file)
  }

  /** Un enlace se abre en el navegador; en la lista de tareas, pulsar en la casilla (los primeros 26 px del elemento) la marca o desmarca. */
  const alPulsar = (e) => {
    const a = e.target?.closest?.('a[href]')
    if (a) { e.preventDefault(); openExternal(a.getAttribute('href')); return }
    const li = e.target?.closest?.('ul[data-check] > li')
    if (!li) return
    if (e.clientX - li.getBoundingClientRect().left > 26) return
    e.preventDefault()
    li.setAttribute('data-checked', li.getAttribute('data-checked') === 'true' ? 'false' : 'true')
    alEscribir()
  }
  const irA = (k) => page?.querySelectorAll('h1, h2, h3')[k]?.scrollIntoView({ block: 'start', behavior: 'smooth' })

  /** El documento ya empieza por su propio título (H1 igual al del artefacto): no se enseña dos veces. */
  const titled = () => { const b = p.a.content.blocks[0]; return b?.type === 'heading' && b.level === 1 && String(b.text).trim() === p.a.title.trim() }

  return (
    <div class="doc-env ax-stage" data-testid="doc-env">
      <input ref={fileIn} type="file" hidden accept="image/png,image/jpeg,image/gif,image/webp" onChange={(e) => { subirImagen(e.currentTarget.files?.[0]); e.currentTarget.value = '' }} />
      <div class="doc-canvas">
        <Show when={p.a.content.cover}><figure class="doc-cover">
          <img src={slideUrl(p.a.id, 0, p.a.revision)} alt={ta('gen.cover_alt', { title: p.a.content.title || p.a.title })} loading="lazy" />
          <button type="button" class="ax-ib" title={ta('gen.cover_remove')} aria-label={ta('gen.cover_remove')} onClick={() => p.aplicar([{ op: 'set', path: '/cover', value: false }])}><Icon name="close" size={14} /></button>
        </figure></Show>
        <div class="doc-sheet">
          <Show when={!titled() && p.a.content.show_title !== false}><input class="doc-title" aria-label={t('art.m_rename')} placeholder={t('uic.title_ph')} value={untitled(p.a) ? '' : p.a.title} maxLength={120}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); page?.focus() } }}
            onChange={(e) => { const v = e.currentTarget.value.trim(); if (!v) p.aplicar([{ op: 'show_title' in p.a.content ? 'set' : 'add', path: '/show_title', value: false }]); else if (v !== p.a.title) p.onRename?.(v) }} /></Show>
          <article ref={page} class="doc-page" style={themeStyle(p.a.content.theme)+';--doc-body:'+face('body')+';--doc-headings:'+face('headings')} contenteditable="true" spellcheck="true" role="textbox" aria-multiline="true"
            aria-label={t('create.doc.page')} data-ph={t('uic.doc_ph')} onInput={alEscribir} onClick={alPulsar}
            onBlur={() => estado() === 'dirty' && guardar()}
            onKeyDown={(e) => {
              if (matchEvent(e, 'Primary+S')) { e.preventDefault(); guardar() }        // «Primary» = ⌘ en macOS, Ctrl en el resto (keymap.js)
              else if (matchEvent(e, 'Primary+B')) { e.preventDefault(); cmd('bold') }
              else if (matchEvent(e, 'Primary+I')) { e.preventDefault(); cmd('italic') }
            }} />
        </div>
      </div>
      <Show when={isEmpty('docs', p.a.content) && !cuenta().chars}><EmptyStart a={p.a} strip /></Show>
      <DockNote text={aviso()} />
      <ViewTools>
          <Popover label={t('uic.outline')} keepFocus align="right" noChevron btnClass="ax-ib" button={<Icon name="list" size={16} />}>
            {(close) => (outline(p.a.content.blocks).length
              ? <For each={outline(p.a.content.blocks)}>{(h, k) => <button role="menuitem" class={`lvl${h.level}`} onClick={() => { irA(k()); close() }}>{h.text}</button>}</For>
              : <p class="ax-menu-note">{t('uic.outline_empty')}</p>)}
          </Popover>
      </ViewTools>
      <Dock>
          <Popover label={t('create.doc.style')} keepFocus button={<Icon name="text" size={16} />}>
            {(close) => <For each={ESTILOS}>{([v, k]) => <button role="menuitem" class={`st-${v}`} aria-current={activeBlock()===v?"true":undefined} onClick={() => { cmd('formatBlock', v); close() }}>{t(k)}</button>}</For>}
          </Popover>
          <PillSep />
          <IconBtn keepFocus icon="table" label={t('create.doc.table')} onClick={() => cmd('insertHTML', tableHtml(3, 3))} />
          <IconBtn keepFocus icon="image" label={t('create.design.t_image')} onClick={() => fileIn?.click()} />
          <Popover label={ta('gen.lists')} keepFocus button={<Icon name="list" size={16} />}>
            {(close) => <>
              <button role="menuitem" onClick={() => { cmd('insertUnorderedList'); close() }}>{t('create.doc.bullets')}</button>
              <button role="menuitem" onClick={() => { cmd('insertOrderedList'); close() }}>{t('create.doc.numbers')}</button>
              <button role="menuitem" onClick={() => { cmd('insertHTML', checklistHtml()); close() }}>{t('uic.checklist')}</button>
            </>}
          </Popover>
          <Popover label={t('uic.insert')} keepFocus button={<Icon name="plus" size={16} />}>
            {(close) => <>
              <button role="menuitem" onClick={() => { cmd('formatBlock', 'pre'); close() }}>{t('create.doc.code')}</button>
              <For each={TONES}>{(tone) => <button role="menuitem" class="doc-tone" data-tone={tone} onClick={() => { cmd('insertHTML', `<p class="doc-callout" data-tone="${tone}">${esc2(getSelection()?.toString()) || '<br>'}</p>`); close() }}>{ta('st.tone_' + tone)}</button>}</For>
              <button role="menuitem" onClick={() => { cmd('insertHorizontalRule'); close() }}>{t('uic.pbreak')}</button>
              <button role="menuitem" onClick={() => { cmd('insertText',new Intl.DateTimeFormat(lang(),{dateStyle:'long'}).format(new Date())); close() }}>{t('doc19.date')}</button>
              <button role="menuitem" onClick={() => { cmd('insertText','«'+(window.getSelection()?.toString() || '…')+'»'); close() }}>{t('doc19.quote')}</button>
              <button role="menuitem" disabled={!outline(p.a.content.blocks).length} onClick={() => { insertReference('toc'); close() }}>{t('doc19.toc')}</button>
              <button role="menuitem" onClick={() => { insertReference('footnote'); close() }}>{t('doc19.annotation')}</button>
            </>}
          </Popover>
          <Popover label={t('doc19.fonts')} button={<Icon name="more" size={16}/>}>
            {()=><div class="doc-fonts">
              <strong>{t('doc19.fonts')}</strong>
              <small>{t('create.doc.words').replace('{n}', String(cuenta().words))} · {t('pst.chars').replace('{n}', String(cuenta().chars))}</small>
              <input class="g-input" type="search" aria-label={t('u4.search')} placeholder={t('u4.search')} value={search()} onInput={e=>setSearch(e.currentTarget.value)}/>
              <div class="doc-scopes">
                <For each={['all','headings','body']}>{key=><button type="button" aria-pressed={scope()===key} onClick={()=>setScope(key)}>{key==='all'?t('desk.all'):t('doc19.'+key)}</button>}</For>
              </div>
              <small>{t('doc19.note')}</small>
              <For each={['used','popular']}>{group=><Show when={filterFonts(group).length}>
                <small>{t('doc19.'+group)}</small>
                <For each={filterFonts(group)}>{name=><button type="button" class="doc-font-row" style={{'--sample': fonts[name]}} aria-pressed={selected(name)}
                  onClick={()=>chooseFamily(name)}>{fontName(name)}<Show when={selected(name)}> ✓</Show></button>}</For>
              </Show>}</For>
              <Show when={!filterFonts('used').length && !filterFonts('popular').length}><small role="status">{t('cust.empty_search')}</small></Show>
            </div>}
          </Popover>
      </Dock>
    </div>
  )
}
