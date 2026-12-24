import { t as t17 } from './../stores/i18n.js'
/**
 * HooksPanel.jsx — CC-02: `/hooks` de SOLO LECTURA. Mapa de eventos frente a Claude Code, hooks internos y ganchos de usuario.
 * No edita ni concede nada (un hook solo restringe; `security` falla cerrado). Los ganchos de usuario se editan donde siempre (hooks.json).
 */
import { createSignal, onMount, Show, For } from 'solid-js'
import axios from 'axios'
import { hooksRows, eventMapRows } from '../services/ccSecurityView.js'

export default function HooksPanel() {
  const [d, setD] = createSignal(null)
  const [err, setErr] = createSignal(false)
  async function cargar() {
    try { setD((await axios.get('/api/cc/hooks')).data); setErr(false) } catch { setErr(true) }
  }
  onMount(cargar)
  return (
    <div class="ah-card" data-testid="hooks-panel">
      <div class="ah-head">
        <span class="ah-title">{t17('hooks.hooks_read_only_ui')}</span>
        <button class="btn btn-glass btn-xs" onClick={cargar} aria-label={t17('hooks.refresh_ui')}>↻</button>
      </div>
      <Show when={!err()} fallback={<div class="sm-note bad">{t17('hooks.could_not_read_hooks_ui')}</div>}>
        <Show when={d()}>
          <ul class="sm-note">
            <For each={d().contract}>{(c) => <li>{c}</li>}</For>
          </ul>
          <Show when={d().error}><div class="sm-note bad">{d().error}</div></Show>
          <div class="ah-sub">{t17('hooks.active_ui')}</div>
          <For each={hooksRows(d())} fallback={<div class="sm-note">{t17('hooks.none_ui')}</div>}>{(h) => (
            <div class="ah-row">
              <span class="ah-name">{h.event} · {h.name}</span>
              <span class="ah-num">{h.origin} · {h.kind}{h.filter ? ` · if ${h.filter}` : ''}{h.onFailure === 'block' || h.onFailure === 'deny' ? ' · falla cerrado' : ''}</span>
            </div>
          )}</For>
          <div class="ah-sub">{t17('hooks.events_compared_with_claude_ui')}</div>
          <For each={eventMapRows(d())}>{(e) => (
            <div class="ah-row"><span class="ah-name">{e.cc}</span><span class="ah-num">{e.interno} / {e.usuario} · {e.estado}</span></div>
          )}</For>
        </Show>
      </Show>
    </div>
  )
}
