/**
 * ModeToggle.jsx — selector de 3 estados al estilo macOS (control segmentado con píldora deslizante):
 *   Andromeda Chat · Ambos · Andromeda Code. Iconos: burbuja (Chat), burbuja + </> (Ambos), </> (Code).
 * value / onChange trabajan con la lista de modos del backend: ['chat'] | ['chat','code'] | ['code'].
 */
import { For } from 'solid-js'
import { t } from '../stores/i18n.js'

export const modesToState = (ms) => {
  const s = new Set(ms || [])
  return s.has('chat') && s.has('code') ? 'both' : s.has('code') ? 'code' : s.has('chat') ? 'chat' : 'both'
}
export const stateToModes = (st) => (st === 'chat' ? ['chat'] : st === 'code' ? ['code'] : ['chat', 'code'])

const Bubble = () => <path d="M4 5.5h12a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H9l-4 3v-3H4a2 2 0 0 1-2-2v-6a2 2 0 0 1 2-2z" />
const Brackets = () => <path d="M8 7 3 12l5 5M16 7l5 5-5 5" />
const ICONS = {
  chat: () => <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><Bubble /></svg>,
  code: () => <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><Brackets /></svg>,
  both: () => (
    <svg width="22" height="16" viewBox="0 0 30 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M2.5 4h9a1.6 1.6 0 0 1 1.6 1.6v4.8A1.6 1.6 0 0 1 11.5 12H7l-3 2.4V12h-1.5A1.6 1.6 0 0 1 1 10.4V5.6A1.6 1.6 0 0 1 2.5 4z" />
      <path d="M21 6l-4 4.5 4 4.5M24.5 6l4 4.5-4 4.5" />
    </svg>
  ),
}

export default function ModeToggle(props) {
  const items = () => [
    { id: 'chat', label: t('mode.chat') }, { id: 'both', label: t('mode.both') }, { id: 'code', label: t('mode.code') },
  ]
  const cur = () => modesToState(props.value)
  const idx = () => items().findIndex(x => x.id === cur())
  return (
    <div class="mode3" role="radiogroup" aria-label={props.label || t('cust.modes')} classList={{ disabled: !!props.disabled }}
      style={`--i:${idx()}`}>
      <span class="mode3-thumb" aria-hidden="true" />
      <For each={items()}>{(it) => (
        <button type="button" role="radio" aria-checked={cur() === it.id} title={it.label} aria-label={it.label}
          class={cur() === it.id ? 'on' : ''} disabled={props.disabled}
          onClick={() => { if (cur() !== it.id) props.onChange(stateToModes(it.id)) }}>
          {ICONS[it.id]()}<span class="mode3-l">{it.label}</span>
        </button>
      )}</For>
    </div>
  )
}
