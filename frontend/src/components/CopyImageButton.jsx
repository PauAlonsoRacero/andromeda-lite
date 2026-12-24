import { toast } from './Toaster.jsx'
/** Botón «Copiar como imagen» de un widget: toma el .mx-card que lo contiene. */
import { copyElementAsImage } from '../services/exportimage.js'
import { t } from '../stores/i18n.js'

export default function CopyImageButton() {
  async function go(e) {
    const card = e.currentTarget.closest('.mx-card')
    if (!card) return
    try {
      const r = await copyElementAsImage(card, card.getAttribute('aria-label'))
      toast.success(r === 'copied' ? t('mx.img.copied') : t('mx.img.downloaded'))
    } catch { toast.error(t('mx.img.failed')) }
  }
  return (
    <span data-no-export>
      <button class="mx-link" onClick={go}>{t('mx.img.copy')}</button>
    </span>
  )
}
