import { installTips } from './tips.js'
// Adaptación progresiva. El control original sigue siendo dueño del formulario,
// la etiqueta, el valor y los eventos. Las listas múltiples conservan el SO.
import { followAnchor } from './floating.js'
import { t } from '../stores/i18n.js'
import '../styles/choice.css'

const rowHeight = 34
const normalize = s => s.normalize('NFD').replace(/\p{M}/gu,'').toLowerCase()
const create = (tag, cls, text='') => {
  const el=document.createElement(tag)
  el.className=cls
  el.textContent=text
  return el
}

function openChoice(select, initial) {
  const panel=create('div','choice-pop')
  panel.popover='manual'
  const list=create('div','choice-list')
  list.id='and-choice-list'
  list.role='listbox'
  const labelled=select.getAttribute('aria-labelledby')?.split(/\s+/).map(id=>document.getElementById(id)?.textContent).join(' ').trim()
  const label=labelled || select.getAttribute('aria-label') || select.labels?.[0]?.innerText || select.title || t('nav.search')
  list.setAttribute('aria-label',label)
  const items=Array.from(select.options).filter(opt=>!opt.closest('[hidden]'))
  const search=items.length>=10 ? create('input','choice-search') : null
  const control=search || select
  if(search) {
    search.type='search'
    search.placeholder=t('nav.search')
    search.role='combobox'
    search.setAttribute('aria-label',label)
    search.setAttribute('aria-expanded','true')
    search.setAttribute('aria-controls',list.id)
    panel.append(search)
  }
  panel.append(list)
  const host=select.closest('dialog,[role=dialog],:popover-open') || document.body
  host.append(panel)
  panel.style.width=Math.max(238,select.offsetWidth)+'px'
  panel.showPopover()
  const abort=new AbortController()
  const listen=(el,name,fn)=>el.addEventListener(name,fn,{capture:true,signal:abort.signal})
  const stop=matchMedia('(max-width:719px)').matches ? ()=>{} : followAnchor(select,panel,'bottom-start')
  const previous=['aria-expanded','aria-controls','aria-activedescendant'].map(k=>[k,select.getAttribute(k)])
  select.setAttribute('aria-expanded','true')
  select.setAttribute('aria-controls',list.id)
  control.focus({preventScroll:true})
  const disabled=o=>o.matches(':disabled')
  let rows=items, active=rows.findIndex(o=>o.selected&&!disabled(o))
  let prefix='',last=0
  function close(focus=true){
    if(abort.signal.aborted)return
    abort.abort()
    observer.disconnect()
    stop()
    panel.remove()
    for(const [k,v] of previous) if(v===null)select.removeAttribute(k);else select.setAttribute(k,v)
    if(focus && select.isConnected)select.focus({preventScroll:true})
  }
  const observer=new MutationObserver(()=>{
    if(!select.isConnected || select.matches(':disabled') || !select.getClientRects().length) close(false)
  })
  observer.observe(document.body,{subtree:true,childList:true})
  const optionsChanged=new MutationObserver(()=>close(false))
  optionsChanged.observe(select,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['disabled','label','hidden','value']})
  abort.signal.addEventListener('abort',()=>optionsChanged.disconnect())
  function pick(o){
    if(!o || disabled(o) || !select.contains(o))return
    close()
    if(o.selected)return
    select.selectedIndex=o.index
    for(const type of ['input','change'])select.dispatchEvent(new Event(type,{bubbles:true}))
  }
  function draw(){
    const virtual=rows.length>=100
    const first=virtual?Math.max(0,Math.floor(list.scrollTop/rowHeight)-5):0
    const end=virtual?Math.min(rows.length,first+24):rows.length
    const frag=document.createDocumentFragment()
    function space(n){if(n){const el=create('div','');el.style.height=n*rowHeight+'px';frag.append(el)}}
    space(first)
    if(!rows.length)frag.append(create('div','choice-row',t('pal.no_results')))
    for(let i=first;i<end;i++){
      const opt=rows[i]
      const el=create('div','choice-row')
      el.id='and-choice-'+i
      el.role='option'
      el.setAttribute('aria-selected',String(opt.selected))
      el.setAttribute('aria-disabled',String(disabled(opt)))
      el.setAttribute('aria-posinset',String(i+1))
      el.setAttribute('aria-setsize',String(rows.length))
      el.classList.toggle('current',i===active)
      if(opt.parentElement.tagName==='OPTGROUP' && (i===first || rows[i-1].parentElement!==opt.parentElement))
        el.append(create('small','choice-group',opt.parentElement.label))
      if(opt.dataset.color){
        const chip=create('span','choice-color')
        chip.style.backgroundColor=opt.dataset.color
        el.append(chip)
      }
      const name=create('span','',opt.label)
      name.style.fontFamily=opt.dataset.font || opt.style.fontFamily
      el.append(name)
      if(opt.selected)el.append(create('b','','✓'))
      el.onclick=()=>pick(opt)
      frag.append(el)
    }
    space(rows.length-end)
    list.replaceChildren(frag)
    if(active>=first && active<end)control.setAttribute('aria-activedescendant','and-choice-'+active)
    else control.removeAttribute('aria-activedescendant')
  }
  function reveal(){
    draw()
    if(active<0)return
    const y=active*rowHeight
    if(y<list.scrollTop) list.scrollTop=y
    else if(y+rowHeight>list.scrollTop+list.clientHeight)list.scrollTop=y+rowHeight-list.clientHeight
    if(rows.length>=100)draw()
  }
  function filter(){
    rows=items.filter(o=>normalize((o.parentElement.label || '')+' '+o.label).includes(normalize(search.value)))
    active=rows.findIndex(o=>!disabled(o))
    list.scrollTop=0
    reveal()
  }
  if(search)search.oninput=filter
  list.onscroll=()=>{if(rows.length>=100)draw()}
  list.onmousedown=e=>e.preventDefault()
  function key(e){
    if(e.isComposing || e.ctrlKey || e.metaKey || e.altKey)return
    const k=e.key
    if(k==='Tab'){close();return}
    if(k==='Escape'){e.preventDefault();e.stopPropagation();close();return}
    if(k==='Enter'||(!search&&k===' ')){
      e.preventDefault();e.stopPropagation();pick(rows[active]);return
    }
    if(['ArrowDown','ArrowUp','Home','End'].includes(k)){
      const step=k==='ArrowUp'||k==='End'?-1:1
      let pos=k==='Home'?-1:k==='End'||(active<0&&step<0)?rows.length:active
      for(let n=0;n<rows.length;n++){
        pos=(pos+step+rows.length)%rows.length
        if(!disabled(rows[pos])){active=pos;break}
      }
    }else if(!search && k.length===1){
      const now=performance.now()
      prefix=(now-last<650?prefix:'')+normalize(k)
      last=now
      const found=rows.findIndex(o=>!disabled(o)&&normalize(o.label).startsWith(prefix))
      if(found>=0)active=found
    }else return
    e.preventDefault()
    e.stopPropagation()
    reveal()
  }
  listen(window,'keydown',key)
  listen(window,'pointerdown',e=>{if(!panel.contains(e.target))close(false)})
  listen(window,'focusin',e=>{if(e.target!==select&&!panel.contains(e.target))close(false)})
  listen(window,'resize',()=>close())
  reveal()
  if(initial){
    if(search && initial.key.length===1 && initial.key!==' '){search.value=initial.key;filter()}
    else if(!['Enter',' '].includes(initial.key))key(initial)
  }
}

export function installChoices(){
  if(!HTMLElement.prototype.showPopover)return
  installTips()
  function handle(e){
    const sel=e.target
    if(!(sel instanceof HTMLSelectElement)||sel.multiple||sel.size>1||sel.matches(':disabled')||e.defaultPrevented)return
    const keyboard=e.type==='keydown'
    if(keyboard && (e.isComposing||e.ctrlKey||e.altKey||e.metaKey||!(['Enter','ArrowDown','ArrowUp','Home','End'].includes(e.key)||e.key.length===1)))return
    if(!keyboard && e.button!==0)return
    e.preventDefault()
    e.stopPropagation()
    if(!document.getElementById('and-choice-list'))openChoice(sel,keyboard?e:null)
  }
  document.addEventListener('mousedown',handle,true)
  document.addEventListener('keydown',handle,true)
}

import './navigation.js'
