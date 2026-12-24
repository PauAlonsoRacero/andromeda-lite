// Conservar la apertura nativa (incluida la búsqueda del navegador).
// Al cerrar, retrasar el atributo open hasta completar la transición.
const active = new WeakMap()
function motion() {
  return !document.body.classList.contains('no-anim') && !matchMedia('(prefers-reduced-motion: reduce)').matches
}
export function disclosure(event) {
  const summary = event.target.closest?.('details > summary')
  if (!summary || event.defaultPrevented || event.target.closest('button,input,select,textarea,a,[contenteditable=true]')) return
  const details = summary.parentElement
  const grid = summary.nextElementSibling
  if (!grid?.classList.contains('disclosure-grid') || !grid.animate) return
  const running = active.get(details)
  if (!motion()) {
    running?.cancel()
    active.delete(details)
    delete details.dataset.disclosing
    delete details.dataset.closing
    return
  }
  event.preventDefault()
  const closing = running ? !details.dataset.closing : details.open
  if (closing) details.dataset.closing = 'true'
  else delete details.dataset.closing
  if (running) { running.reverse(); return }
  details.dataset.disclosing = "true"
  details.open = true
  const animation = grid.animate([{gridTemplateRows:'0fr'}, {gridTemplateRows:'1fr'}],
    {duration:280, easing:'cubic-bezier(.2,.8,.2,1)'})
  active.set(details, animation)
  if (closing) { animation.currentTime = 280; animation.reverse() }
  animation.onfinish = () => {
    if (active.get(details) !== animation) return
    active.delete(details)
    if (details.dataset.closing) details.open = false
    delete details.dataset.disclosing
    delete details.dataset.closing
  }
}

// Desplazar el subrayado sin modificar la geometría de las pestañas.
function slideIndicator(event) {
  const tab = event.target.closest?.('[role=tab]')
  const group = tab?.closest('[role=tablist]')
  if (!group || !motion() || group.matches('.mac-seg,.mode-toggle,.exp-tabs,.pal-tabs')) return
  const prev = [...group.querySelectorAll('[role=tab][aria-selected=true]')].find(t=>t.closest('[role=tablist]')===group)
  if (!prev || prev === tab) return
  const from = prev.getBoundingClientRect()
  requestAnimationFrame(() => {
    if (!tab.isConnected || tab.getAttribute('aria-selected') !== 'true') return
    const to = tab.getBoundingClientRect()
    if (!to.width) return
    tab.style.setProperty('--tab-start', 'translateX('+(from.x-to.x)+'px) scaleX('+from.width/to.width+')')
    tab.classList.add('tab-moving')
    setTimeout(() => { tab.classList.remove('tab-moving'); tab.style.removeProperty('--tab-start') }, 240)
  })
}
document.addEventListener('click', disclosure)
document.addEventListener('click', slideIndicator, true)
