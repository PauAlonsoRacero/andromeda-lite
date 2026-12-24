import { createSignal, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import Icon from './Icon.jsx'
import '../styles/expandable-search.css'

export default function ExpandableSearch(props) {
  let button, field
  const [active, setActive] = createSignal(false)
  const open = () => active() || !!props.value
  function enter() {
    setActive(true)
    queueMicrotask(() => field?.focus())
  }
  function escape(event) {
    if (event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    if (props.value) props.onChange('')
    else { setActive(false); button.focus() }
  }
  return <div class={`expand-search ${props.class || ''}`} classList={{open:open(),filled:!!props.value}}
    onFocusOut={e=>{ if (!e.currentTarget.contains(e.relatedTarget)) setActive(false) }} onKeyDown={escape}>
    <button ref={button} class="mac-iconbtn" aria-label={props.label} aria-expanded={open()} type="button" onClick={enter}>
      <Icon name="search" size={16}/>
    </button>
    <input ref={el=>{field=el;props.inputRef?.(el)}} type="search" tabindex={open()?0:-1} aria-hidden={!open()}
      value={props.value} aria-label={props.label} placeholder={props.label} onFocus={()=>setActive(true)}
      onInput={e=>props.onChange(e.currentTarget.value)} />
    <Show when={props.value}><button class="mac-iconbtn" type="button" aria-label={t('common.close')}
      onClick={()=>{ props.onChange(''); enter() }}><Icon name="close" size={13}/></button></Show>
  </div>
}
