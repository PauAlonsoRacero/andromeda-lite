import './disclosure.js'
// Los widgets con teclado propio reciben primero el evento y pueden consumirlo.
function members(group, selector) {
  return [...group.querySelectorAll(selector)].filter(el =>
    el.closest('[role=menu],[role=tablist]') === group && !el.matches(':disabled,[aria-disabled=true]') && el.getClientRects().length)
}
export function navigateGroup(event) {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return
  const group = event.target.closest?.('[role=tablist],[role=menu]')
  if (!group || event.target.closest('input,textarea,select,[contenteditable=true],[role=textbox]')) return
  const tabs = group.matches('[role=tablist]')
  const vertical = !tabs || group.getAttribute('aria-orientation') === 'vertical'
  const keys = vertical ? ['ArrowUp','ArrowDown'] : ['ArrowLeft','ArrowRight']
  const key = event.key
  if (![...keys,'Home','End'].includes(key)) return
  const items = members(group, tabs ? '[role=tab]' : '[role^=menuitem],button,a[href]')
  if (!items.length) return
  const index = items.findIndex(el=>el.contains(event.target))
  if (index < 0) return
  if (tabs && !vertical && getComputedStyle(group).direction === 'rtl') keys.reverse()
  const next = key==='Home' ? 0 : key==='End' ? items.length-1 :
    (index + (key===keys[0] ? -1 : 1) + items.length) % items.length
  event.preventDefault()
  const target = items[next]
  target.focus({preventScroll:true})
  target.scrollIntoView({block:'nearest',inline:'nearest'})
  if (tabs && target.getAttribute('aria-selected')!=='true') target.click()
}
document.addEventListener('keydown', navigateGroup)
