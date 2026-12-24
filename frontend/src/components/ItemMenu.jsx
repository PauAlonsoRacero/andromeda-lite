import { menuNext } from '../services/menuKeys.js'
import { followAnchor } from '../services/floating.js'
/**
 * ItemMenu.jsx — menú contextual (estilo macOS) anclado a un botón. Se pinta en un Portal con posición fija, así que no lo recorta
 * ningún contenedor con overflow. Si no cabe debajo se abre hacia arriba. Admite atajos de una letra, submenú y elementos «peligrosos».
 *
 * props:
 *   anchor   Elemento o DOMRect del botón que lo abre
 *   items    [{ id, label, icon?, key?, danger?, sep?, disabled?, sub?: [{ id, label, icon?, glyph?, testId?, disabled? }] }]
 *   onPick   (id, subId?) => void
 *   onClose  () => void
 */
import { createEffect, createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import { Portal } from 'solid-js/web'

export const MENU_ICONS = {
  archive: () => <path d="M1.5 2h13v3h-13zM2.5 5v8.5h11V5M6 8h4"/>,
  pin: () => <path d="M6.2 1.8h3.6M6.5 1.8l-.3 5.2C4.9 7.6 4.2 8.5 4.2 9.6h7.6c0-1.1-.7-2-2-2.6l-.3-5.2M8 9.6v4.9"/>,
  rename: () => <path d="M10.8 2.7l2.5 2.5M2.5 13.5l.7-3L11 2.7l2.3 2.3-7.8 7.8z"/>,
  duplicate: () => <path d="M5.5 5.5h7v7h-7zM3.5 10.5v-7h7"/>,
  link: () => <path d="M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2-2a2.6 2.6 0 0 0-3.7-3.7l-.6.6M9.2 6.8a2.6 2.6 0 0 0-3.7 0l-2 2a2.6 2.6 0 0 0 3.7 3.7l.6-.6"/>,
  share: () => <path d="M6 7a2 2 0 1 0 0-.01M11.5 5a1.7 1.7 0 1 0 0-.01M2.5 13c.3-2 1.7-3 3.5-3s3.2 1 3.5 3M10.5 9.6c1.5-.2 2.7.6 3 2.4"/>,
  move: () => <path d="M3 13.2V9.4A2.4 2.4 0 0 1 5.4 7H13M10.4 3.9 13.5 7l-3.1 3.1"/>,
  trash: () => <path d="M2.8 4.2h10.4M6 4.2V2.8h4v1.4M4.2 4.2l.6 8.3a1 1 0 0 0 1 .9h4.4a1 1 0 0 0 1-.9l.6-8.3"/>,
  folder: () => <path d="M2.5 5a1 1 0 0 1 1-1h3l1.3 1.5h4.7a1 1 0 0 1 1 1V11.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1z"/>,
  open: () => <path d="M6.5 3.5H4a1 1 0 0 0-1 1v7.5a1 1 0 0 0 1 1h7.5a1 1 0 0 0 1-1V9.5M9 2.5h4.5V7M13.3 2.7 7.5 8.5"/>,
}
export const MenuIcon = (p) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{Object.hasOwn(MENU_ICONS, p.name) && MENU_ICONS[p.name]()}</svg>
)

export default function ItemMenu(props) {
  let el, subEl, parent
  const [on, setOn] = createSignal(false)
  const [subOf, setSubOf] = createSignal(null)
  const cur = () => props.items.find(x => x.id === subOf())
  const buttons = menu => [...menu.querySelectorAll('button:not(:disabled)')]
  const close = () => props.onClose?.()
  const dismiss = () => {
    const anchor = props.anchor
    close()
    anchor.focus?.({ preventScroll: true })
  }
  const onDown = e => {
    if (!el.contains(e.target) && !subEl?.contains(e.target) && !props.anchor.contains?.(e.target)) close()
  }
  const openSub = (it, ev) => {
    if (it.disabled) { setSubOf(null); return }
    parent = ev.currentTarget
    setSubOf(it.sub ? it.id : null)
  }
  const onKey = e => {
    if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return
    const child = subEl?.contains(e.target)
    const list = buttons(child ? subEl : el)
    const index = list.indexOf(e.target)
    const key = e.key
    if (key === 'Tab') { close(); return }
    if (key === 'Escape' || key === 'ArrowLeft') {
      if (subOf()) {
        setSubOf(null)
        parent?.focus({ preventScroll: true })
      } else dismiss()
    } else if (key === 'ArrowRight' && !child && e.target.hasAttribute('aria-haspopup')) {
      e.target.click()
      queueMicrotask(() => { if (subEl?.isConnected) buttons(subEl)[0]?.focus() })
    } else {
      const shortcut = !child && key.length === 1 && props.items.find(x => x.key?.toLowerCase() === key.toLowerCase() && !x.disabled)
      if (shortcut) props.onPick?.(shortcut.id)
      else {
        const next = menuNext(list.map(btn=>btn.querySelector('.ctxm-lbl')?.textContent || btn.textContent), index, key)
        if(next<0)return
        if(!child)setSubOf(null)
        list[next].focus()
      }
    }
    e.preventDefault()
    e.stopPropagation()
  }
  createEffect(() => {
    const anchor = props.anchor
    const frame = requestAnimationFrame(() => {
      setOn(true)
      buttons(el)[0]?.focus({ preventScroll: true })
    })
    const stop = followAnchor(anchor, el, props.placement, 8)
    onCleanup(() => { cancelAnimationFrame(frame); stop() })
  })
  createEffect(() => {
    if (!cur()?.sub) return
    const frame = requestAnimationFrame(() => {
      stop = followAnchor(parent, subEl, 'right-start', 2)
    })
    let stop
    onCleanup(() => { cancelAnimationFrame(frame); stop?.() })
  })
  onMount(() => {
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('keydown', onKey, true)
    window.addEventListener('blur', close)
    onCleanup(() => {
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('keydown', onKey, true)
      window.removeEventListener('blur', close)
    })
  })

  return (
    <Portal>
      <div ref={el} class={`ctxm${on() ? ' on' : ''}`} role="menu" data-menu={props.kind} aria-label={props.label}>
        <For each={props.items}>{(it) => (
          <Show when={!it.sep} fallback={<div class="ctxm-sep" role="separator" />}>
            <button data-testid={it.testId} role={it.checkbox ? "menuitemcheckbox" : it.checked == null ? "menuitem" : "menuitemradio"} aria-checked={it.checked} class={`ctxm-it${it.danger ? ' danger' : ''}${subOf() === it.id ? ' open' : ''}`} aria-disabled={!!it.disabled} tabindex="-1" aria-haspopup={it.sub ? "menu" : undefined} aria-expanded={it.sub ? subOf() === it.id : undefined}
              onMouseEnter={(e) => openSub(it, e)}
              onClick={(e) => { if(it.disabled)return; if (it.sub) { openSub(it, e); return } props.onPick?.(it.id) }}>
              <Show when={it.glyph}><span class="ctxm-ico">{it.glyph()}</span></Show>
              <Show when={it.icon}><span class="ctxm-ico"><MenuIcon name={it.icon} /></span></Show>
              <span class="ctxm-lbl">{it.label}</span><Show when={it.checked}><span aria-hidden="true">✓</span></Show>
              <Show when={it.key}><kbd class="ctxm-key">{it.key}</kbd></Show>
              <Show when={it.sub}><svg class="ctxm-chev" width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.5 2.5 8 6l-3.5 3.5"/></svg></Show>
            </button>
          </Show>
        )}</For>
      </div>
      <Show when={cur()?.sub}>
        <div ref={subEl} class="ctxm on sub" role="menu" style={{visibility:"hidden"}}>
          <For each={cur().sub}>{(s) => (
            <button data-testid={s.testId} role="menuitem" class="ctxm-it" aria-disabled={!!s.disabled} tabindex="-1" onClick={() => !s.disabled && props.onPick?.(cur().id, s.id)}>
              <span class="ctxm-ico">{s.glyph ? s.glyph() : <MenuIcon name={s.icon || "folder"} />}</span><span class="ctxm-lbl">{s.label}</span>
            </button>
          )}</For>
        </div>
      </Show>
    </Portal>
  )
}
