import { createSignal } from 'solid-js'
import { t } from '../stores/i18n.js'

// Razonamiento del modelo, plegado por defecto (como en ChatGPT, Claude y Gemini). Texto plano: nunca HTML.
export default function ThinkingBlock(props) {
  const [open, setOpen] = createSignal(false)
  const words = () => (props.text || '').trim().split(/\s+/).filter(Boolean).length
  return (
    <details class="msg-think" open={open()} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <span class="msg-think-ico" aria-hidden="true">✦</span>
        <span>{t('think.title')}</span>
        <span class="msg-think-n">{t('think.words').replace('{n}', words())}</span>
      </summary><div class="disclosure-grid"><div>
      <pre class="msg-think-body">{props.text}</pre>
    </div></div></details>
  )
}
