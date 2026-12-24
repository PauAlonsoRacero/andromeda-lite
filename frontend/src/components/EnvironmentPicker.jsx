/**
 * EnvironmentPicker.jsx — «Elegir entorno» de Andromeda Code (como el de Claude Code): este ordenador, simuladores iOS y
 * Android, máquinas virtuales (macOS, Windows, Linux) y el contenedor Linux. Lo no disponible sale atenuado con el motivo
 * («Solo en macOS», «Instala Xcode»…). Arrancar un entorno apagado pide confirmación.
 *
 * Props: { value: id elegido, onChange(id, env), compact: botón pequeño para la fila del compositor }
 */
import { createSignal, createResource, For, Show, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import '../styles/environments.css'
import { t } from '../stores/i18n.js'
import { openCodePane } from '../stores/codePane.js'
import { agrupar, elegido, iconOf, groupKey, subtitulo, labelOf, actionUrl, LIST_MS } from '../services/environments.js'

export async function fetchEnvironments(refresh = false) {
  const r = await axios.get('/api/code/environments', { params: refresh ? { refresh: 1 } : {} })
  return r.data?.environments || []
}

/** Arranca (o abre el motor de contenedores). La confirmación la pide quien llama, EN LÍNEA: window.confirm no siempre aparece en
 *  WKWebView (pywebview) y antes «Arrancar» no hacía nada en el Mac. Lanza con la respuesta del servidor si falla. */
export async function startEnvironment(env) {
  await axios.post(actionUrl(env.id, 'start'), { confirm: true })
  return true
}

export default function EnvironmentPicker(props) {
  const [open, setOpen] = createSignal(false)
  const [busy, setBusy] = createSignal('')
  const [err, setErr] = createSignal('')
  const [list, { refetch }] = createResource(() => fetchEnvironments(false), { initialValue: [] })
  const actual = () => elegido(list(), props.value || 'local')
  let root

  const timer = setInterval(() => { if (open()) refetch() }, LIST_MS)
  const fuera = (e) => { if (open() && root && !root.contains(e.target)) setOpen(false) }
  const tecla = (e) => { if (e.key === 'Escape' && open()) setOpen(false) }
  onMount(() => { document.addEventListener('mousedown', fuera); document.addEventListener('keydown', tecla) })
  onCleanup(() => { clearInterval(timer); document.removeEventListener('mousedown', fuera); document.removeEventListener('keydown', tecla) })

  // UI-B: elegir NO arranca nada: abre el panel Entornos, que enseña el estado y la acción (arrancar, instalar, abrir el motor…).
  // Lo no instalado también se puede elegir: así se ve «Cómo instalarlo» en vez de una fila muerta.
  const elegir = (env) => {
    setErr('')
    props.onChange?.(env.id, env)
    if (env.kind !== 'local') openCodePane('envs')
    setOpen(false)
  }

  return (
    <div class="envpick" classList={{ 'envpick-compact': !!props.compact }} ref={root}>
      <button type="button" class="envpick-btn" aria-haspopup="listbox" aria-expanded={open()}
        onClick={() => { setOpen(!open()); if (!open()) return; refetch() }}>
        <Show when={actual()} fallback={<span>{t('env.choose')}</span>}>
          <Icon name={iconOf(actual().kind)} size={props.compact ? 13 : 15} />
          <span class="envpick-name">{props.value ? labelOf(actual(), t) : (props.compact ? labelOf(actual(), t) : t('env.choose'))}</span>
        </Show>
        <Icon name="chevronDown" size={12} />
      </button>
      <Show when={open()}>
        <div class="envpick-menu" role="listbox" aria-label={t('env.choose')}>
          <div class="envpick-head">
            <span>{t('env.choose')}</span>
            <button type="button" class="envpick-refresh" title={t('env.refresh')} aria-label={t('env.refresh')}
              onClick={async () => { await fetchEnvironments(true); refetch() }}>
              <Icon name="refresh" size={13} />
            </button>
          </div>
          <For each={agrupar(list())}>{(g) => (
            <div class="envpick-group" role="group" aria-label={t(groupKey(g.kind))}>
              <div class="envpick-glabel">{t(groupKey(g.kind))}</div>
              <For each={g.items}>{(env) => (
                <button type="button" role="option" class="envpick-item"
                  classList={{ 'is-off': !env.available, 'is-on': env.state === 'booted', 'is-sel': env.id === actual()?.id }}
                  aria-selected={env.id === actual()?.id} disabled={!!busy()}
                  onClick={() => elegir(env)}>
                  <span class="envpick-ic"><Icon name={iconOf(env.kind)} size={16} /></span>
                  <span class="envpick-txt">
                    <span class="envpick-label">{labelOf(env, t)}</span>
                    <span class="envpick-sub">{busy() === env.id ? t('env.starting') : subtitulo(env, t)}</span>
                  </span>
                  <Show when={env.available && env.kind !== 'local'}>
                    <span class="envpick-dot" classList={{ on: env.state === 'booted', busy: env.state === 'starting' }} aria-hidden="true" />
                  </Show>
                  <Show when={env.id === actual()?.id}><Icon name="check" size={14} /></Show>
                </button>
              )}</For>
            </div>
          )}</For>
          <Show when={err()}><div class="envpick-err" role="alert">{err()}</div></Show>
        </div>
      </Show>
    </div>
  )
}
