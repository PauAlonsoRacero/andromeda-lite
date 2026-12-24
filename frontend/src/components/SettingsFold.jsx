import { createSignal, createUniqueId } from 'solid-js'
import '../styles/settingsFold.css'

export default function SettingsFold(props) {
  const [open, setOpen] = createSignal(!!props.open)
  const id = createUniqueId()
  return <section class="settings-fold">
    <button type="button" aria-controls={id} aria-expanded={open()} onClick={() => setOpen(!open())}>
      <span>{props.title}</span><b>{props.value}</b>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16"><path d="M3 6l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>
    </button>
    <div id={id} class="settings-fold-body" inert={!open()} aria-hidden={!open()}><div>{props.children}</div></div>
  </section>
}
