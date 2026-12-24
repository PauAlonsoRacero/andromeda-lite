/** PermModeChip.jsx — CC-09: indicador del modo de permisos (ask / accept_edits / plan) y ciclo rápido. Mayús+Tab lo gestiona el compositor con
 * `handleCycleKey` (services/permmode.js). El chip nunca ofrece «saltar permisos»; las reglas block/ask siguen mandando en cualquier modo.
 * `rule` (opcional): la última regla que permitió algo («permitido por la regla X»); es solo informativa. */
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { ct } from '../services/cc2Text.js'
import { cycle, labelKey, normalize } from '../services/permmode.js'

export default function PermModeChip(props) {
  const mode = () => normalize(props.mode)
  return (
    <span class="perm-chip" data-mode={mode()} role="status">
      <button class="btn btn-glass" type="button" title={ct('pm.cycle')} aria-label={`${ct('pm.chip')}: ${t(labelKey(mode()))}`}
              onClick={() => props.onChange?.(cycle(mode()))}>{t(labelKey(mode()))}</button>
      <Show when={props.rule}><span class="perm-rule">{ct('pm.by_rule', { r: props.rule })}</span></Show>
      <Show when={props.unattended}><span class="perm-unattended">{ct('pm.unattended')}</span></Show>
    </span>
  )
}
