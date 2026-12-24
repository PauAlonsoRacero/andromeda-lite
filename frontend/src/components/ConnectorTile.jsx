/**
 * ConnectorTile.jsx — ficha plegable de Ajustes → Conectores, la misma para MCP y CLI.
 * Al desplegarse ocupa todo el ancho de la rejilla: las demás fichas se deslizan a su sitio nuevo (FLIP), el contenido crece
 * en altura y la cabecera pulsada no se mueve de debajo del cursor. Al plegarse, lo mismo al revés.
 * props: id, icon, name, state ('online' | 'warning' | ''), stateLabel, open, onToggle(abierta), children.
 */
import { createSignal, createUniqueId, onCleanup, Show } from 'solid-js'
import '../styles/settingsFold.css'

const MS = 280
const EASE = 'cubic-bezier(.2,.8,.2,1)'
const still = () => document.body.classList.contains('no-anim') || matchMedia('(prefers-reduced-motion: reduce)').matches

/** Aplica `change` (cambia el ancho de una ficha) y anima desde la posición anterior. */
function relayout(tile, change) {
  const tiles = [...tile.parentElement.children]
  const before = tiles.map(el => el.getBoundingClientRect())
  change()
  // La ficha pulsada puede pasar a otra fila: se compensa con el desplazamiento para que siga bajo el cursor
  const scroller = tile.closest('.cfg-content')
  const own = before[tiles.indexOf(tile)]
  if (scroller) scroller.scrollTop += tile.getBoundingClientRect().top - own.top
  if (still()) return
  tiles.forEach((el, i) => {
    const from = before[i], to = el.getBoundingClientRect()
    if (Math.max(from.bottom, to.bottom) < 0 || Math.min(from.top, to.top) > innerHeight) return
    const move = `translate(${from.left - to.left}px,${from.top - to.top}px)`
    if (el === tile && to.width > from.width) {
      el.animate([{ transform: move, clipPath: `inset(0 ${to.width - from.width}px 0 0 round 14px)` }, { transform: 'none', clipPath: 'inset(0 0 0 0 round 14px)' }], { duration: MS, easing: EASE })
    } else if (from.left !== to.left || from.top !== to.top) {
      el.animate([{ transform: move }, { transform: 'none' }], { duration: MS, easing: EASE })
    }
  })
}

export default function ConnectorTile(props) {
  const id = createUniqueId()
  const [wide, setWide] = createSignal(!!props.open)      // ocupa la fila entera (y el contenido está montado)
  const [shown, setShown] = createSignal(!!props.open)    // contenido desplegado
  let tile, timer
  onCleanup(() => clearTimeout(timer))
  function toggle() {
    clearTimeout(timer)
    if (shown()) {
      setShown(false)
      props.onToggle?.(false)
      timer = setTimeout(() => relayout(tile, () => setWide(false)), still() ? 0 : MS)
      return
    }
    if (!wide()) relayout(tile, () => setWide(true))
    void tile.offsetHeight       // el contenido se pinta plegado antes de crecer: si no, no hay transición
    setShown(true)
    props.onToggle?.(true)
  }
  return (
    <section class="mcp-tile" data-connector={props.id} classList={{ expanded: wide() }} ref={tile}>
      <button type="button" aria-expanded={shown()} aria-controls={id} onClick={toggle}>
        <span class="mcp-logo" aria-hidden="true">{props.icon}</span><span class="mcp-tile-name">{props.name}</span>
        <span class="mcp-dot" role="img" aria-label={props.stateLabel} title={props.stateLabel} classList={{ online: props.state === 'online', warning: props.state === 'warning' }} />
        <svg class="mcp-chev" aria-hidden="true" width="14" height="14" viewBox="0 0 16 16"><path d="M3 6l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
      </button>
      <div id={id} class="mcp-tile-fold" data-open={shown()} inert={!shown()}><div>
        <Show when={wide()}><div class="mcp-tile-body">{props.children}</div></Show>
      </div></div>
    </section>
  )
}
