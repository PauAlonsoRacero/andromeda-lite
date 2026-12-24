/**
 * PluginStyles.jsx — estilos de salida que traen los plugins (ECO-07), dentro de Ajustes → Estilo de respuesta.
 * Cada estilo está pendiente o aprobado: solo los aprobados se pueden elegir; aprobar o quitar es una acción expresa. Solo cambia el tono.
 * props: value (id del estilo global activo), onPick(id)
 */
import { For, Show, createSignal, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import { pluginStyles, pluginStylesLimit, loadPluginStyles, setStyleApproval } from '../stores/pluginstyles.js'
import { groupByPlugin, canApproveMore } from '../services/pluginstyles.js'

export default function PluginStyles(props) {
  const [err, setErr] = createSignal('')
  onMount(loadPluginStyles)
  const groups = () => groupByPlugin(pluginStyles())
  async function toggle(s) {
    setErr('')
    if (s.approved && props.value === s.id) props.onPick('normal')          // al retirar el estilo activo se vuelve al normal
    const e = await setStyleApproval(s, !s.approved)
    if (e) setErr(!s.approved && !canApproveMore(pluginStyles(), pluginStylesLimit()) ? t('pst.limit').replace('{n}', pluginStylesLimit()) : t('pst.error'))
  }
  return (
    <Show when={groups().length}>
      <div class="pst-box" data-testid="plugin-styles">
        <p class="pst-note">{t('pst.desc')}</p>
        <For each={groups()}>{(g) => (
          <div>
            <p class="pst-group-name">{g.name}</p>
            <ul class="pst-rows">
              <For each={g.styles}>{(s) => (
                <li class="pst-row" classList={{ on: props.value === s.id }} data-style-id={s.id}>
                  <button type="button" class="pst-main" disabled={!s.approved} aria-pressed={props.value === s.id} data-testid="pst-use"
                    onClick={() => props.onPick(s.id)}>
                    <span class="pst-label">{s.label}</span>
                    <span class="pst-meta">{s.approved ? (props.value === s.id ? t('pst.active') : t('pst.use')) : t('pst.pending')} · {t('pst.chars').replace('{n}', s.chars)} · {s.preview}</span>
                  </button>
                  <button type="button" class="btn btn-glass pst-btn" data-testid="pst-approve" onClick={() => toggle(s)}>{s.approved ? t('pst.revoke') : t('pst.approve')}</button>
                </li>
              )}</For>
            </ul>
          </div>
        )}</For>
        <Show when={err()}><p class="pst-err" role="alert">{err()}</p></Show>
      </div>
    </Show>
  )
}
