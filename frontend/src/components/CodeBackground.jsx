/**
 * CodeBackground.jsx — HAR-A03: procesos en segundo plano de la carpeta de Code (los lanza el agente con
 * `run_command {background: true}`). Lista con estado, puerto y duración; salida de cada uno y botón «Detener».
 * Pregunta cada 1,5 s si hay algo vivo y cada 8 s si no; deja de preguntar al desmontarse.
 */
import { createSignal, For, Show, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import '../styles/environments.css'
import { errorMessage } from '../services/errors.js'
import { ordenar, estado, siguiente, listUrl, tailUrl, duracion, sinAnsi } from '../services/bgprocs.js'
import { usableFolderId } from '../stores/codeFolders.js'

export default function CodeBackground(props) {
  const [list, setList] = createSignal([])
  const [open, setOpen] = createSignal(null)       // id cuya salida se ve
  const [out, setOut] = createSignal('')
  const [err, setErr] = createSignal('')
  let timer = null
  let vivo = true

  async function tick() {
    // UI-B: carpeta de la sesión que ya no existe → no se pregunta (antes salía «No encontrado — la carpeta no existe»); el aviso
    // con acciones lo da el terminal (CodeFolderNotice).
    if (props.folderId && !usableFolderId()) { setList([]); setErr(''); if (vivo) timer = setTimeout(tick, siguiente([])); return }
    try {
      const procs = ordenar((await axios.get(listUrl(props.folderId))).data.processes)
      setList(procs); setErr('')
      if (open()) {
        try { setOut(sinAnsi((await axios.get(tailUrl(open()))).data.output)) } catch { setOut('') }
      }
    } catch (e) { setErr(errorMessage(e)) }
    if (vivo) timer = setTimeout(tick, siguiente(list()))
  }
  onMount(tick)
  onCleanup(() => { vivo = false; clearTimeout(timer) })

  async function detener(id) {
    try { await axios.delete(`/api/code/background/${encodeURIComponent(id)}`) } catch (e) { setErr(errorMessage(e)) }
    clearTimeout(timer); tick()
  }
  const ver = (id) => { setOpen(open() === id ? null : id); setOut(''); clearTimeout(timer); tick() }

  return (
    <Show when={list().length || err()}>
      <section class="code-bg" aria-label={t('code.bg.title')}>
        <h4 class="section-title">{t('code.bg.title')}</h4>
        <Show when={err()}><p class="env-note warn" role="alert">{err()}<button class="btn btn-ghost" onClick={() => { clearTimeout(timer); tick() }}>{t('err.retry')}</button></p></Show>
        <ul class="code-bg-list">
          <For each={list()}>{(p) => (
            <li class={`code-bg-item is-${estado(p)}`}>
              <div class="code-bg-row">
                <span class={`code-bg-dot is-${estado(p)}`} aria-hidden="true" />
                <code class="code-bg-cmd" title={p.command}>{p.command}</code>
                <span class="code-bg-meta">
                  {t(`code.bg.${estado(p)}`)}{p.alive ? '' : ` (${p.exit_code})`}
                  <Show when={p.port}> · {t('code.bg.port')} {p.port}</Show> · {duracion(p.started)}
                </span>
                <button class="btn btn-glass" aria-expanded={open() === p.id} onClick={() => ver(p.id)}>{open() === p.id ? t('code.bg.hide') : t('code.bg.output')}</button>
                <Show when={p.alive}><button class="btn btn-glass" onClick={() => detener(p.id)}>{t('code.bg.stop')}</button></Show>
              </div>
              <Show when={open() === p.id}>
                <pre class="code-bg-out" aria-live="polite">{out() || t('code.bg.no_output')}</pre>
              </Show>
            </li>
          )}</For>
        </ul>
      </section>
    </Show>
  )
}
