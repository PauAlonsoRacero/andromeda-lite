/**
 * StylePicker.jsx — estilo de ESTA conversación (ECO-07). Solo aparece si hay algún estilo de plugin aprobado: sin plugins no añade nada.
 * Vacío = el de Ajustes. Solo cambia el tono, nunca los permisos.
 */
import { For, Show, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import { conversations, activeConvId, setConversationStyle, clearConversationStyle } from '../stores/chat.js'
import { pluginStyles, loadPluginStyles } from '../stores/pluginstyles.js'
import { groupByPlugin, isPluginStyle, approvedIds } from '../services/pluginstyles.js'
import { OUTPUT_STYLES } from '../services/sessionmenu.js'

export default function StylePicker() {
  onMount(loadPluginStyles)
  const conv = () => conversations().find(c => c.id === activeConvId())
  const groups = () => groupByPlugin(pluginStyles(), true)
  const value = () => {
    const v = conv()?.outputStyle || ''
    return isPluginStyle(v) && !approvedIds(pluginStyles()).has(v) ? '' : v         // un estilo ya no aprobado vuelve al de Ajustes
  }
  const change = (e) => { const v = e.currentTarget.value; const c = conv(); if (!c) return; v ? setConversationStyle(c.id, v) : clearConversationStyle(c.id) }
  return (
    <Show when={conv() && groups().length}>
      <label class="pst-picker" data-testid="style-picker">
        <span>{t('pst.chat_label')}</span>
        <select class="g-input" value={value()} onChange={change} aria-label={t('pst.chat_label')}>
          <option value="">{t('pst.global')}</option>
          <optgroup label={t('pst.builtin')}>
            <For each={OUTPUT_STYLES}>{(s) => <option value={s}>{t(`style.${s}`)}</option>}</For>
          </optgroup>
          <For each={groups()}>{(g) => (
            <optgroup label={g.name}><For each={g.styles}>{(s) => <option value={s.id}>{s.label}</option>}</For></optgroup>
          )}</For>
        </select>
      </label>
    </Show>
  )
}
