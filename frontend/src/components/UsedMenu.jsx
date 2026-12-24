import { followAnchor } from '../services/floating.js'
/**
 * UsedMenu.jsx — «Usado en esta sesión» (Fase 4.3): filas-botón con menú lateral. Abre con hover (retraso ~120 ms), foco de teclado y
 * clic/toque (alterna); cierra con Esc. El menú va en un Portal (el panel recorta su contenido) y sale hacia el lado con espacio.
 * Los elementos son clicables: abren el archivo (vista previa), la URL (pestaña nueva, marcada como contenido no fiable) o el panel
 * de memoria/skills que ya existe (no se duplican interfaces).
 */
import { For, Show, createSignal, createEffect, onCleanup } from 'solid-js'
import { Portal } from 'solid-js/web'
import { usedRows } from '../stores/progress.js'
import { rowSummary, usedRowEmpty } from '../services/progress.js'
import { openPreview } from '../stores/preview.js'
import { convPlace } from '../stores/place.js'
import { setSkillTarget, setMemoryTarget } from '../stores/usedTarget.js'
import { emit } from '../stores/events.js'
import { t } from '../stores/i18n.js'
import Icon from './Icon.jsx'
import { openExternal, searchUrl } from '../services/openurl.js'

// UX-006: la skill usada abre Personalizar (ya no «Memoria»). El detalle concreto lo recoge CustomizePanel al cargar el catálogo.
function openSkill(name) {
  setSkillTarget(name)
  window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: 'customize' }))
}

const OPEN_DELAY = 120
const MENU_W = 280

function Row(props) {
  const [open, setOpen] = createSignal(false)
  let btn, timer, skipFocus = false
  const row = () => usedRows()[props.id]
  const empty = () => usedRowEmpty(props.id, row())
  let menu
  createEffect(() => {
    if (!open()) return
    let dispose
    const frame = requestAnimationFrame(() => {
      dispose = followAnchor(btn, menu, 'left-start', 6)
    })
    onCleanup(() => { cancelAnimationFrame(frame); dispose?.() })
  })
  const show = () => { if (!empty()) setOpen(true) }
  const later = () => { clearTimeout(timer); timer = setTimeout(show, OPEN_DELAY) }
  const hideLater = () => { clearTimeout(timer); timer = setTimeout(() => setOpen(false), 160) }   // zona de tolerancia para cruzar al menú
  onCleanup(() => clearTimeout(timer))
  const onKey = e => {
    if (e.key === 'Escape' && open()) {
      e.stopPropagation()
      clearTimeout(timer)
      setOpen(false)
      skipFocus = document.activeElement !== btn
      btn.focus({ preventScroll: true })
      return
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
    e.preventDefault()
    e.stopPropagation()
    clearTimeout(timer)
    show()
    const previous = e.target
    requestAnimationFrame(() => {
      if (!open() || !menu?.isConnected) return
      const entries = [...menu.querySelectorAll('button:not(:disabled)')]
      const index = entries.indexOf(previous)
      const next = e.key === 'Home' ? 0 : e.key === 'End' ? entries.length - 1
        : e.key === 'ArrowUp' ? (index <= 0 ? entries.length - 1 : index - 1)
        : (index + 1) % entries.length
      entries[next]?.focus()
    })
  }
  const memTitle = (i) => (i.kind === 'profile' ? t('side.memory_profile') : i.kind === 'recalls' ? t('side.memories_n').replace('{n}', i.n) : i.title)
  const label = () => {
    const r = row(); if (!r || !r.count) return ''
    if (props.id === 'docs') return rowSummary(r, i => String(i.path).split('/').pop())
    if (props.id === 'web') return r.sources ? t('side.sources_n').replace('{n}', r.sources) : t('side.searches_n').replace('{n}', r.searchCount || r.count)
    if (props.id === 'memory') { const u = r.items.find(i => i.state === 'forgotten') || r.items.find(i => i.state === 'updated'); return `${u?.state === 'forgotten' ? t('desk19.mem_forget') : u ? t('side.updated') : t('side.read')} · ${rowSummary(r, memTitle)}` }
    if (props.id === 'folders') return `${t('side.folders_n').replace('{n}', r.count)} · ${t('side.files_n').replace('{n}', r.files)}`
    return rowSummary(r, i => i.name)
  }
  const act = (fn) => () => { setOpen(false); fn() }
  return (
    <div class="sp-urow" onMouseEnter={later} onMouseLeave={hideLater} onKeyDown={onKey}>
      <button ref={btn} type="button" class={`sp-used-btn${empty() ? ' off' : ''}`} disabled={empty()} aria-haspopup="menu" aria-expanded={open()}
        onFocus={() => { if (skipFocus) { skipFocus = false; return } later() }} onBlur={hideLater} onClick={() => { clearTimeout(timer); open() ? setOpen(false) : show() }}>
        <span class="sp-used-ico">{props.icon()}</span><span class="sp-used-k">{props.label}</span>
        <Show when={props.id === 'web' && row()?.items?.length}>
          <span class="sp-fav-row" aria-hidden="true">
            <For each={row().items.slice(0, 3)}>{(g) => <span class="sp-fav" title={g.domain}>{(g.domain || '?').charAt(0).toUpperCase()}</span>}</For>
            <Show when={row().sources > 3}><span class="sp-fav-more">+{row().sources - 3}</span></Show>
          </span>
        </Show>
        <span class="sp-used-v">{label()}</span>
      </button>
      <Show when={open()}>
        <Portal>
          <div ref={menu} class="sp-menu" onFocusIn={() => clearTimeout(timer)} onFocusOut={hideLater} role="menu" style={{ visibility:"hidden", width: `${MENU_W}px` }}
            onMouseEnter={() => clearTimeout(timer)} onMouseLeave={hideLater} onKeyDown={onKey}>
            <Show when={props.id === 'docs'}><For each={row().items}>{(i) => (i.project
              ? <div role="menuitem" class="sp-mi" title={i.path}>{String(i.path).split('/').pop()}</div>
              : <button role="menuitem" class="sp-mi" onClick={act(() => openPreview(i.path, convPlace().project || null, [], convPlace().folder))} title={i.path}>{String(i.path).split('/').pop()}</button>)}</For></Show>
            <Show when={props.id === 'folders'}>
              <For each={row().items}>{(g) => (<>
                <div class="sp-mi-h" title={g.dir}>{g.name}</div>
                <For each={g.files}>{(f) => <button role="menuitem" class="sp-mi" onClick={act(() => openPreview(f.path, convPlace().project || null, row().items.flatMap(dir => dir.files.map(file => file.path)), convPlace().folder))} title={f.path}>{f.name}{f.written ? ` · ${t('side.updated')}` : ''}</button>}</For>
              </>)}</For>
            </Show>
            <Show when={props.id === 'web'}>
              <Show when={(row().searches || []).length}>
                <div class="sp-mi-h">{t('side.searches_n').replace('{n}', row().searches.length)}</div>
                <For each={row().searches}>{(q) => <button role="menuitem" class="sp-mi sp-mi-link" onClick={act(() => openExternal(searchUrl(q)))} title={q}><span class="sp-mi-ic">⌕</span>{q}<span class="sp-mi-go">↗</span></button>}</For>
              </Show>
              <div class="sp-mi-h">{t('side.visited')} · <span class="sp-badge">{t('side.untrusted')}</span></div>
              <For each={row().items}>{(g) => (<>
                <div class="sp-mi-h">{t('side.domain_pages').replace('{d}', g.domain).replace('{n}', g.count)}</div>
                <For each={g.urls.filter(u => /^https?:\/\//i.test(u))}>{(u) => (
                  <button role="menuitem" class="sp-mi sp-mi-link" onClick={act(() => openExternal(u))} title={u}><span class="sp-mi-ic"><Icon name="globe" size={13} /></span>{(g.titles && g.titles[u]) || u}<span class="sp-mi-go">↗</span></button>
                )}</For>
              </>)}</For>
            </Show>
            <Show when={props.id === 'memory'}><For each={row().items}>{(i) => <button role="menuitem" class="sp-mi" onClick={act(() => { setMemoryTarget(i); emit('open-settings', 'memory') })}>{i.state === 'forgotten' ? t('desk19.mem_forget') : i.state === 'updated' ? t('side.updated') : t('side.read')} · {memTitle(i)}{i.total > 1 ? ' · ×'+i.total : ''}</button>}</For></Show>
            <Show when={props.id === 'skills'}><For each={row().items}>{(i) => <button role="menuitem" class="sp-mi" onClick={act(() => openSkill(i.name))}>{i.name}</button>}</For></Show>
            <Show when={row().more > 0}><div class="sp-mi-h">{t('side.see_all').replace('{n}', row().more)}</div></Show>
          </div>
        </Portal>
      </Show>
    </div>
  )
}
export default function UsedMenu(props) {
  return (
    <div class="sp-used-list">
      <Show when={!usedRowEmpty("web",usedRows().web)}><Row id="web" label={t('side.web')} icon={props.icons.web} /></Show>
      <Show when={!usedRowEmpty("memory",usedRows().memory)}><Row id="memory" label={t('side.memory')} icon={props.icons.memory} /></Show>
      <Show when={!usedRowEmpty("folders",usedRows().folders)}><Row id="folders" label={t('side.folders')} icon={props.icons.docs} /></Show>
      <Show when={!usedRowEmpty("docs",usedRows().docs)}><Row id="docs" label={t('side.docs')} icon={props.icons.docs} /></Show>
      <Show when={!usedRowEmpty("skills",usedRows().skills)}><Row id="skills" label={t('side.skill')} icon={props.icons.skill} /></Show>
    </div>
  )
}
