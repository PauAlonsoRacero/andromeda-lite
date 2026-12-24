/** parts.jsx — piezas de interfaz comunes a los entornos: botón de icono, menú desplegable, zoom y exportar. */
import { createSignal, createEffect, Show, For, onCleanup } from 'solid-js'
import { attachPanel, menuNext } from '../../services/panel16.js'
import { t, lang } from '../../stores/i18n.js'
import { formatsOf, ARTIFACT_TYPES } from '../registry.js'
import { call, at } from '../studio/studio.js'
import { ta } from './art2Text.js'
import { ZOOMS, zoomStep, exportRows, formatName } from '../../services/artifactshell.js'
import Icon from '../../components/Icon.jsx'

/** Botón cuadrado de icono (28 px) con tooltip y etiqueta accesible. */
export function IconBtn(p) {
  return (
    <button type="button" class={`ax-ib${p.on ? ' on' : ''}${p.class ? ` ${p.class}` : ''}`} title={p.label} aria-label={p.label}
      aria-pressed={p.pressed === undefined ? undefined : !!p.pressed} disabled={p.disabled} data-tool={p.tool}
      onMouseDown={(e) => p.keepFocus && e.preventDefault()} onClick={p.onClick}>
      <Icon name={p.icon} size={16} />{p.children}
    </button>
  )
}

/** Menú desplegable: botón + lista que se cierra al elegir, con Escape o al pulsar fuera. */
export function Popover(p) {
  const [open, setOpen] = createSignal(false)
  let root, panel, initial='Home'
  const trigger = () => root.querySelector('button')
  const controls = () => [...panel.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled)')]
  const close = () => {
    const restore = panel?.contains(document.activeElement)
    setOpen(false)
    if (restore || p.exportMenu) trigger()?.focus({preventScroll:true})
  }
  createEffect(() => {
    if (!open()) return
    const form = panel.querySelector('input,textarea,select,form')
    if(form) {
      panel.setAttribute('role','dialog')
      trigger().setAttribute('aria-haspopup','dialog')
    } else for(const child of controls()) {
      if(!child.hasAttribute('role'))child.setAttribute('role','menuitem')
      child.tabIndex=-1
    }
    onCleanup(attachPanel(trigger(),panel,()=>setOpen(false),{
      placement: root.closest('.ax-bar, .ax-composer') ? (p.align==='right' ? 'top-end' : 'top-start') : p.align==='right' ? 'bottom-end' : 'bottom-start',
      focus:p.keepFocus && initial==='pointer' ? false : () => controls().at(initial==='End'?-1:0),
    }))
  })
  function onKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return
    if (!open()) {
      if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return
      initial=['ArrowUp','End'].includes(e.key)?'End':'Home'
      setOpen(true)
    } else {
      if(panel.getAttribute('role')==='dialog')return
      if(e.key==='Tab'){close();return}
      const items=controls()
      const i=menuNext(items.map(el=>el.textContent),items.indexOf(e.target),e.key)
      if(i<0)return
      items[i].focus()
    }
    e.preventDefault()
    e.stopPropagation()
  }
  function toggle(e) {
    initial=e.detail?'pointer':'Home'
    setOpen(!open())
  }
  return (
    <span class={`ax-pop${p.class ? ' ' + p.class : ''}`} ref={root} onKeyDown={onKey}>
      <button type="button" class={p.btnClass || 'ax-ib wide'} aria-haspopup="menu" aria-expanded={open()} title={p.label} aria-label={p.label}
        onMouseDown={(e) => p.keepFocus && e.preventDefault()} onClick={toggle}>
        {p.button}<Show when={!p.noChevron}><Icon name="chevron" size={12} class="ax-chev" /></Show>
      </button>
      <Show when={open()}>
        <div ref={panel} tabindex="-1" aria-label={p.label} class={`ax-menu${p.align === 'right' ? ' right' : ''}`} role="menu" onMouseDown={(e) => p.keepFocus && e.preventDefault()}>{p.children(close)}</div>
      </Show>
    </span>
  )
}

export const PillSep = () => <span class="ax-pill-sep" aria-hidden="true" />

/** Selector de zoom «100 % ▾»: pasos fijos, acercar/alejar y «Ajustar» (si el tipo lo ofrece). */
export function ZoomMenu(p) {
  return (
    <Popover label={t('uic.zoom')} align="right" btnClass="ax-ib wide ax-zoom" button={<span>{p.value} %</span>}>
      {(close) => (
        <>
          <button role="menuitem" onClick={() => { p.onChange(zoomStep(p.value, 1)); close() }}>{t('uic.zoom_in')}</button>
          <button role="menuitem" onClick={() => { p.onChange(zoomStep(p.value, -1)); close() }}>{t('uic.zoom_out')}</button>
          <Show when={p.onFit}><button role="menuitem" onClick={() => { p.onFit(); close() }}>{t('uic.fit')}</button></Show>
          <hr />
          <For each={ZOOMS}>{(z) => <button role="menuitemradio" aria-checked={z === p.value} onClick={() => { p.onChange(z); close() }}>{z} %</button>}</For>
        </>
      )}
    </Popover>
  )
}

/** Menú de exportación: un enlace de descarga por formato del tipo (lo valida el servidor). */
export function ExportMenu(p) {
  const href = (f) => `/api/art/${p.a.id}/export?fmt=${encodeURIComponent(f)}`
  /** El mismo contenido en otro entorno: un artefacto nuevo, con el mismo estilo; el de ahora no se toca. */
  const send = async (to) => {
    try {
      const r = await call(at(p.a.id, '/send'), { to })
      window.dispatchEvent(new CustomEvent('andromeda:art-open', { detail: { id: r.id } }))
    } catch (e) { p.onErr?.(String(e.message || e)) }
  }
  return (
    <Popover exportMenu label={t('uic.export')} align="right" btnClass={p.icon ? 'ax-ib' : 'ax-btn'} noChevron={p.icon}
      button={p.icon ? <Icon name="download" size={16} /> : <span>{t('uic.export')}</span>}>
      {(close) => <>
        <For each={exportRows(formatsOf(p.a.type))}>{(r) => (
          <div class="ax-exp">
            <a role="menuitem" tabindex="-1" class="ax-menu-a" href={href(r.fmt)} download onClick={close}>{formatName(r.fmt, ta)}</a>
            <For each={r.scales}>{(f) => <a role="menuitem" tabindex="-1" class="ax-menu-a" href={href(f)} download onClick={close} aria-label={`${formatName(r.fmt, ta)} ${f.split('@')[1]}`}>{f.split('@')[1].replace('x', '×')}</a>}</For>
          </div>
        )}</For>
        <Show when={!p.empty && ['slides', 'docs', 'sheet'].includes(p.a.type)}>
          <a role="menuitem" tabindex="-1" class="ax-menu-a" href={`/api/art/${p.a.id}/bundle?lang=${lang()}`} download onClick={close} data-testid="export-bundle">{ta('st.x_bundle')}</a>
        </Show>
        <Show when={!p.empty}>
          <hr /><p class="ax-menu-note">{ta('st.x_send')}</p>
          <For each={ARTIFACT_TYPES.filter((x) => x.id !== 'data' && x.id !== p.a.type)}>{(x) => (
            <button role="menuitem" onClick={() => { close(); send(x.id) }}><Icon name={x.icon} size={14} />{t(x.labelKey)}</button>
          )}</For>
        </Show>
      </>}
    </Popover>
  )
}
