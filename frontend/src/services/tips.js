import { followAnchor } from './floating.js'

// Un único tooltip para controles de icono y etiquetas truncadas.
const menuOpen = el => el.hasAttribute('aria-haspopup') && el.getAttribute('aria-expanded')==='true'

export function installTips() {
  let anchor, tip, title, timer, stop, last=-Infinity
  function hide() {
    clearTimeout(timer)
    if (!anchor) return
    if(title && !anchor.hasAttribute('title'))anchor.title=title
    if(tip){
      last=performance.now()
      const rest=(anchor.getAttribute('aria-describedby')||'').split(' ').filter(id=>id!==tip.id).join(' ')
      if(rest)anchor.setAttribute('aria-describedby',rest)
      else anchor.removeAttribute('aria-describedby')
      stop?.()
      tip.remove()
    }
    anchor=tip=stop=null
  }
  function show(e) {
    if(e.pointerType==='touch'||!(e.target instanceof Element))return
    if(tip?.contains(e.target)||anchor?.contains(e.target)){ if(tip) clearTimeout(timer);return }
    const el=e.target.closest('button[title],button[aria-label],.lib-name,.pj-card-name')
    if(!el || el.disabled || menuOpen(el) || el.closest('[role=menu],.choice-pop,.turns13'))return
    const text=el.innerText.trim()
    const label=el.title || el.getAttribute('aria-label') || text
    if(!label || (text && el.scrollWidth<=el.clientWidth+1))return
    hide()
    anchor=el
    title=el.title
    if(title)el.removeAttribute('title')
    const warm=performance.now()-last<300
    timer=setTimeout(()=>{
      if(!el.isConnected||!el.getClientRects().length||menuOpen(el)){hide();return}
      tip=document.createElement('div')
      tip.id='and-tooltip'
      tip.role='tooltip'
      tip.className='and-tooltip'+(warm?' warm':'')
      tip.textContent=label
      tip.popover='manual'
      const host=el.closest('dialog,[role=dialog],:popover-open') || document.body
      host.append(tip)
      tip.showPopover()
      el.setAttribute('aria-describedby',((el.getAttribute('aria-describedby')||'')+' '+tip.id).trim())
      stop=followAnchor(el,tip,'top',5)
    },warm?0:500)
  }
  function leave(e){
    if(!anchor||(!anchor.contains(e.target)&&!tip?.contains(e.target)))return
    if(e.relatedTarget instanceof Node && (anchor.contains(e.relatedTarget)||tip?.contains(e.relatedTarget)))return
    clearTimeout(timer)
    timer=setTimeout(hide,120)
  }
  document.addEventListener('pointerover',show,true)
  document.addEventListener('focusin',show,true)
  document.addEventListener('pointerout',leave,true)
  document.addEventListener('focusout',leave,true)
  document.addEventListener('pointerdown',hide,true)
  window.addEventListener('blur',hide)
  document.addEventListener('scroll',hide,true)
  window.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&tip && !anchor?.closest('.cfg-overlay')){e.stopPropagation();e.preventDefault()}
    hide()
  },true)
}
