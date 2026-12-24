import { t as t17 } from './../stores/i18n.js'
/**
 * ConfigPrecedence.jsx — CC-31: «qué valor rige y por qué» + matriz clave × ámbito. Solo lectura.
 * Lo sensible hallado en el repositorio se muestra como IGNORADO con su motivo: un repositorio no cambia lo sensible.
 */
import { createSignal, createEffect, Show, For } from 'solid-js'
import axios from 'axios'
import { precedenceRows, matrixRows } from '../services/ccSecurityView.js'

export default function ConfigPrecedence(props) {
  const [d, setD] = createSignal(null)
  const [err, setErr] = createSignal(false)
  const [matriz, setMatriz] = createSignal(false)
  async function cargar() {
    try { setD((await axios.get('/api/cc/config-precedence', { params: props.folderId ? { folder_id: props.folderId } : {} })).data); setErr(false) } catch { setErr(true) }
  }
  createEffect(() => { props.folderId; cargar() })
  const vista = () => precedenceRows(d())
  return (
    <div class="ah-card" data-testid="config-precedence">
      <div class="ah-head">
        <span class="ah-title">{t17('configprecedence.settings_priority_read_only_ui')}</span>
        <button class="btn btn-glass btn-xs" onClick={() => setMatriz(!matriz())}>{matriz() ? 'Valores' : 'Matriz'}</button>
      </div>
      <Show when={!err()} fallback={<div class="sm-note bad">{t17('configprecedence.could_not_determine_priority_ui')}</div>}>
        <Show when={d()}>
          <For each={vista().warnings}>{(w) => <div class="sm-note bad">{t17('configprecedence.ignored_ui')} {w}</div>}</For>
          <Show when={!matriz()} fallback={
            <For each={matrixRows(d())}>{(m) => (
              <div class="ah-row"><span class="ah-name">{m.key}{m.sensitive ? ' (sensible)' : ''}</span>
                <span class="ah-num">admin: {m.managed} {t17('configprecedence.user_ui')} {m.usuario} {t17('configprecedence.project_ui')} {m.proyecto}</span></div>
            )}</For>}>
            <For each={vista().rows}>{(r) => (
              <div class="ah-row" title={r.why}>
                <span class="ah-name">{r.key}</span>
                <span class="ah-num">{r.value} · {r.scope}{r.locked ? ' · bloqueado' : ''}{r.ignored.length ? ' · ' + r.ignored.join('; ') : ''}</span>
              </div>
            )}</For>
          </Show>
        </Show>
      </Show>
    </div>
  )
}
