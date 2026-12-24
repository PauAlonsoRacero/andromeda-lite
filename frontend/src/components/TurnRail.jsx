import { createEffect, createMemo, createSignal, For, Show, onCleanup, onMount } from 'solid-js'
import { chatState, activeConvId } from '../stores/chat.js'
import { t } from '../stores/i18n.js'
import { followAnchor } from '../services/floating.js'
import { outputCards } from '../services/reveal.js'
import { titleOf } from '../services/fileCard.js'
import { openPreview } from '../stores/preview.js'
import { convPlace } from '../stores/place.js'
import { Cover } from './FileCard.jsx'

const PITCH = 10          // alto de cada raya, igual que en .turns13 button
/** Archivos creados en la respuesta de un turno. */
const filesOf = turn => outputCards(turn.reply?.metadata?.agent_outputs, turn.reply?.metadata?.file_actions, convPlace()).filter(f => f.path)

export default function TurnRail(props) {
  let rail, frame, timeout
  const [active, setActive] = createSignal(0)
  const [hover, setHover] = createSignal(null)
  const turns = createMemo(() => {
    const list = []
    chatState.messages.forEach((m,index)=>{
      if (m.role==='user') list.push({index, number:list.length, msg:m})
      else if (list.length) list.at(-1).reply=m
    })
    return list
  })
  const [expanded,setExpanded]=createSignal(-1)
  const groupSize=()=>turns().length>120?Math.ceil(turns().length/24):1
  const group=i=>Math.floor(i/groupSize())
  const compact=i=>groupSize()>1&&group(i)!==expanded()
  const label = turn => (turn.number+1)+' · '+(turn.msg.content||'').slice(0,95)
  const reduced = () => document.body.classList.contains('no-anim') || matchMedia('(prefers-reduced-motion: reduce)').matches
  function select(turn) {
    props.reveal()
    cancelAnimationFrame(frame)
    const until=performance.now()+2500
    frame=requestAnimationFrame(function locate(){
      const root=rail?.parentElement?.querySelector('.chat-scroll18')
      const user=root?.querySelectorAll('.msg-user')[turn.number]
      // Un turno antiguo se monta al pedirlo: se espera a que exista.
      if(!user&&performance.now()<until){
        frame=requestAnimationFrame(locate)
        return
      }
      const target=user
      if (!target) return
      const start=root.scrollTop
      const delta=target.getBoundingClientRect().top-root.getBoundingClientRect().top-18
      const from=performance.now()
      function move(now) {
        const k=reduced()?1:Math.min(1,(now-from)/280)
        root.scrollTop=start+delta*(1-(1-k)**3)
        if(k<1) frame=requestAnimationFrame(move)
        else if(!reduced()) target.animate([{backgroundColor:'rgba(122,130,255,.22)'},{backgroundColor:'transparent'}],600)
      }
      move(from)
      setActive(turn.number)
    })
  }
  function show(turn,button) {
    clearTimeout(timeout)
    setExpanded(group(turn.number))
    setHover({turn,button})
  }
  function hide() { clearTimeout(timeout);timeout=setTimeout(()=>{setHover(null);setExpanded(-1)},180) }
  function key(e) {
    if(e.key==='Escape'){hover()?.button.focus();setHover(null);return}
    if(!['ArrowUp','ArrowDown','Home','End'].includes(e.key))return
    const buttons=Array.from(rail.querySelectorAll('button'))
    const i=buttons.indexOf(e.target)
    if(i<0)return
    e.preventDefault()
    const n=e.key==='Home'?0:e.key==='End'?buttons.length-1:i+(e.key==='ArrowDown'?1:-1)
    const index=Math.max(0,Math.min(n,buttons.length-1))
    setExpanded(group(index))
    buttons[index]?.focus()
  }
  function scale(e) {
    if(reduced()||e.pointerType==='touch')return
    const rect=rail.getBoundingClientRect()
    const y=e.clientY-rect.top+rail.scrollTop
    const i=groupSize()>1?Number(e.target.closest("button")?.dataset.index||0):Math.floor(y/PITCH)
    const prev=Number(rail.dataset.prev||0)
    rail.dataset.prev=i
    for(const mid of [prev,i]){
      for(let j=Math.max(0,mid-4);j<=mid+4;j++){
        const button=rail.children[j]
        if(!button)continue
        const near=Math.exp(-((y-button.offsetTop-PITCH/2)**2)/260)
        button.firstElementChild.style.transform=`scale(${1+1.5*near},${1+.5*near})`
      }
    }
  }
  createEffect(()=>{
    activeConvId()
    setActive(0);setHover(null);setExpanded(-1)
    onCleanup(()=>{cancelAnimationFrame(frame);clearTimeout(timeout)})
  })
  createEffect(()=>{
    const list=turns()
    const skip=props.hidden
    if(!list.length)return
    const id=requestAnimationFrame(()=>{
      const root=rail?.parentElement?.querySelector('.chat-scroll18')
      if (!root)return
      const visible=list.filter(x=>x.index>=skip)
      const entries=new Map()
      const observer=new IntersectionObserver(changes=>{
        for(const entry of changes) {
          if(entry.isIntersecting) entries.set(entry.target,Number(entry.target.dataset.turn))
          else entries.delete(entry.target)
        }
        if(entries.size)setActive(Math.min(...entries.values()))
      },{root})
      root.querySelectorAll('.msg-user').forEach((el,i)=>{
        if(visible[i]){el.dataset.turn=visible[i].number;observer.observe(el)}
      })
      stop=()=>observer.disconnect()
    })
    let stop
    onCleanup(()=>{cancelAnimationFrame(id);stop?.()})
  })
  return <Show when={turns().length>1}>
    <nav ref={rail} class="turns13" aria-label={t('ui13.turns')} onKeyDown={key} onPointerMove={scale}
      onPointerLeave={()=>{hide();for(const el of rail.children)el.firstElementChild.style.transform=''}}
      onFocusOut={hide} onScroll={()=>setHover(null)}>
      <For each={turns()}>{turn=><button data-index={turn.number}
        classList={{cluster:compact(turn.number),folded:compact(turn.number)&&turn.number%groupSize()!==0}}
        aria-current={(compact(turn.number)?group(active())===group(turn.number)&&turn.number%groupSize()===0:active()===turn.number)?'location':undefined}
        aria-label={label(turn)} tabindex={(compact(turn.number)?group(active())===group(turn.number)&&turn.number%groupSize()===0:active()===turn.number)?0:-1}
        onFocus={e=>show(turn,e.currentTarget)} onPointerEnter={e=>show(turn,e.currentTarget)}
        onClick={()=>select(turn)}>
        <i/>
      </button>}</For>
    </nav>
    <Show when={hover()}>{h=>{
      let el, settle
      const turn=()=>h().turn
      const files=()=>filesOf(turn())
      // El mismo panel se desliza de una raya a otra; la primera vez aparece ya en su sitio.
      createEffect(()=>onCleanup(followAnchor(h().button,el,'right',8)))
      onMount(()=>{settle=setTimeout(()=>el.classList.add('sliding'),120)})
      onCleanup(()=>clearTimeout(settle))
      return <div ref={el} class="turn-tip13" data-testid="turn-preview" onKeyDown={key} onPointerEnter={()=>clearTimeout(timeout)}
        onFocusIn={()=>clearTimeout(timeout)} onPointerLeave={hide} onFocusOut={hide}>
        <p>{(turn().msg.content||'').trim().slice(0,420)}</p>
        <Show when={files().length}><div class="tt-files">
          <For each={files().slice(0,2)}>{file=><button title={file.path} onClick={()=>{setHover(null);openPreview(file.path,file.project||null,[],file.folder)}}>
            <Cover file={file}/><span>{titleOf(file.path)}</span>
          </button>}</For>
          <Show when={files().length>2}><small>+{files().length-2}</small></Show>
        </div></Show>
      </div>
    }}</Show>
  </Show>
}
