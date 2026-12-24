import { groupTitle, previewStyle } from '../services/optionPreview.js'
/**
 * Dropdown.jsx — botón que despliega un menú con animación (mismo estilo que el selector de lenguaje de Codex).
 * props: icon (JSX opcional a la izquierda), value, options [{ id, label, hint?, dot? }], onPick(id), ariaLabel, placeholder, footer (JSX opcional), align ('left'|'right'), width,
 *        plain (texto discreto sin caja, como la fila del compositor de Code), up (el menú se abre hacia arriba).
 * Teclado: ↑/↓ mueven, Enter elige, Escape y clic fuera cierran. Con prefers-reduced-motion no anima.
 */
import { createEffect, createSignal, createUniqueId, For, Show, onCleanup, createMemo } from 'solid-js'
import { attachPanel, menuNext } from '../services/panel16.js'
import { t } from '../stores/i18n.js'

export default function Dropdown(props) {
  const [open, setOpen] = createSignal(false)
  const [cursor, setCursor] = createSignal(-1)
  const [filter,setFilter]=createSignal('')
  const [scroll,setScroll]=createSignal(0)
  const id=createUniqueId()
  let trigger,menuEl,search,list
  const options=()=>props.options || []
  const current=createMemo(()=>options().find(o=>o.id===props.value))
  const visible=createMemo(()=>options().filter(o=>[o.group,o.label,o.hint].join(' ').toLocaleLowerCase().includes(filter().toLocaleLowerCase())))
  const virtual=()=>visible().length>=100
  const start=()=>virtual()?Math.max(0,Math.floor(scroll()/36)-5):0
  const rendered=createMemo(()=>virtual()?visible().slice(start(),start()+24):visible())
  const active=()=>cursor()>=start()&&cursor()<start()+rendered().length?id+'-'+cursor():undefined
  function move(i) {
    setCursor(i)
    queueMicrotask(()=>{
      if(!open() || i<0)return
      if(virtual()) {
        if(i*36<list.scrollTop) list.scrollTop=i*36
        else if((i+1)*36>list.scrollTop+list.clientHeight)list.scrollTop=(i+1)*36-list.clientHeight
        setScroll(list.scrollTop)
      } else list.querySelector('.cur')?.scrollIntoView({block:'nearest'})
    })
  }
  function openMenu() {
    setFilter('')
    setScroll(0)
    setOpen(true)
    move(visible().findIndex(o=>o.id===props.value))
  }
  function close() {setOpen(false)}
  function pick(o) {
    if(!o || o.disabled)return
    close()
    trigger.focus({preventScroll:true})
    props.onPick?.(o.id)
  }
  function applyFilter(text) {
    setFilter(text)
    setScroll(0)
    if(list)list.scrollTop=0
    move(visible().findIndex(o=>!o.disabled))
  }
  function key(e) {
    if(e.altKey||e.ctrlKey||e.metaKey||e.isComposing)return
    if(e.key==='Tab'){if(open())close();return}
    if(e.target!==trigger && e.target!==search)return
    if(e.key==='Enter'||(e.key===' '&&e.target===trigger)) {
      if(!open())return
      e.preventDefault()
      pick(visible()[cursor()])
      return
    }
    if(e.key.length===1 && e.target===search)return
    if(!['Home','End','ArrowDown','ArrowUp'].includes(e.key)&&e.key.length!==1)return
    e.preventDefault()
    if(!open())openMenu()
    if(e.key.length===1 && options().length>=10) {applyFilter(e.key);return}
    const labels=visible().map(o=>String(o.label))
    let i=menuNext(labels,cursor(),e.key)
    for(let n=0;n<labels.length&&visible()[i]?.disabled;n++)
      i=menuNext(labels,i,e.key==='Home'?'ArrowDown':e.key==='End'?'ArrowUp':e.key)
    if(i>=0&&!visible()[i]?.disabled)move(i)
  }
  createEffect(()=>{
    if(!open())return
    const placement=(props.up?'top':'bottom')+(props.align==='right'?'-end':'-start')
    onCleanup(attachPanel(trigger,menuEl,close,{placement,focus:()=>menuEl.querySelector('input')||trigger}))
  })
  return (
    <div class="lang-menu-wrap" classList={{ plain: !!props.plain }} onKeyDown={key}>
      <button type="button" class="lang-trigger" ref={trigger} role="combobox" aria-controls={open()?id:undefined} aria-activedescendant={open()?active():undefined} aria-haspopup="listbox" aria-expanded={open()} aria-label={props.ariaLabel ? `${props.ariaLabel}: ${current()?.label ?? props.placeholder ?? ''}` : undefined} title={props.title}
        style={props.width && props.width !== 'auto' ? `min-width:${props.width}` : ''} onClick={() => (open() ? close() : openMenu())}>
        <Show when={props.icon}><span class="lang-ico" aria-hidden="true">{props.icon}</span></Show>
        <Show when={current()?.dot !== undefined}><span class="lang-dot" classList={{ ok: !!current()?.dot }} /></Show>
        <span class="lang-name">{current()?.label ?? props.placeholder ?? ''}</span>
        <svg class="lang-chev" classList={{ open: open() }} width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </button>
      <Show when={open()}>
        <div class="lang-menu" ref={menuEl}>
          <Show when={options().length>=10}>
            <input ref={search} class="choice-search" type="search" role="combobox" aria-expanded="true" aria-controls={id} aria-activedescendant={active()}
              aria-label={t('nav.search')} placeholder={t('nav.search')} value={filter()} onInput={e=>applyFilter(e.currentTarget.value)} />
          </Show>
          <div class="lang-list16" id={id} role="listbox" aria-label={props.ariaLabel || props.placeholder || current()?.label}
               ref={list} onScroll={e=>setScroll(e.currentTarget.scrollTop)}>
            <Show when={!visible().length}><div role="status">{t('pal.no_results')}</div></Show>
            <div style={{height:start()*36+'px'}} />
            <For each={rendered()}>
              {(o, i) => (
                <button type="button" tabindex="-1" role="option" disabled={o.disabled} id={id+'-'+(start()+i())}
                  aria-selected={props.value === o.id} aria-setsize={visible().length} aria-posinset={start()+i()+1}
                  class="lang-opt" classList={{ on: props.value === o.id, cur: cursor() === start()+i(), virtual:virtual() }}
                  onMouseMove={() => setCursor(start()+i())} onClick={() => pick(o)}>
                  <Show when={o.dot !== undefined}><span class="lang-dot" classList={{ ok: !!o.dot }} /></Show>
                  <Show when={groupTitle(visible(),start()+i(),start())}>{group => <small class="choice-group">{group()}</small>}</Show>
                  {o.icon}
                  <Show when={o.preview?.color}><span aria-hidden="true" class="choice-color" style={{'background-color':o.preview.color}} /></Show>
                  <span class="lang-opt-name" style={previewStyle(o.preview)}>{o.label}</span>
                  <Show when={props.value === o.id}><b aria-hidden="true" class="choice-check">✓</b></Show>
                  <Show when={o.hint}><span class="lang-opt-state">{o.hint}</span></Show>
                </button>
              )}
            </For>
            <div style={{height:Math.max(0,visible().length-start()-rendered().length)*36+'px'}} />
          </div>
          <Show when={props.footer}><div class="lang-foot">{props.footer(close)}</div></Show>
        </div>
      </Show>
    </div>
  )
}
