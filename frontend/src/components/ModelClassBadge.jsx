/**
 * ModelClassBadge.jsx — etiqueta de clase del modelo (adaptado / compatible / solo chat). `compact` = etiqueta corta.
 * PERF-2: vive aparte para que el selector del chat (ChatSettings, en el trozo de App) no arrastre ModelReliability.jsx
 * entero; ModelReliability.jsx la sigue exportando para quien la importe desde allí.
 */
import { t } from '../stores/i18n.js'
import { CLASS_KEY, CLASS_SHORT, classOf } from '../lib/modelClass.js'

export default function ModelClassBadge(props) {
  const c = () => classOf({ x: props.cls }, 'x')
  return (
    <small class="ias-hint mc-badge" data-class={c()} title={[t(CLASS_KEY[c()]), props.reason].filter(Boolean).join(' · ')}>
      {t(props.compact ? CLASS_SHORT[c()] : CLASS_KEY[c()])}
    </small>
  )
}
