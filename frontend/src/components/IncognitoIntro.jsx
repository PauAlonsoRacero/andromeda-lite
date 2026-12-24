// Texto de bienvenida; en incógnito avisa si Ollama puede dejar datos de la conversación en el disco (backend: core/ollama_disk.py).
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { isPro } from '../stores/edition.js'
import { forcedModel } from '../stores/activeModel.js'
import { diskTrace } from '../services/chatModels.js'
import '../styles/incognito-intro.css'

export default function IncognitoIntro(props) {
  const models = () => forcedModel() ? diskTrace().filter(m => m === forcedModel()) : diskTrace()
  const mac = /Mac/.test(navigator.platform)
  return <>
    <Show when={!props.noteOnly}>{t(isPro() ? 'chat.pro_subtitle' : 'incognito.subtitle')}</Show>
    <Show when={props.on && models().length}>
      <div class="incog-trace" role="note" data-testid="incognito-trace">
        <p>{t('incognito.trace').replace('{m}', models().join(', '))}</p>
        <p>{t(mac ? 'incognito.trace_mac' : 'incognito.trace_env')}</p>
        <code>{mac ? 'launchctl setenv OLLAMA_KV_CACHE_DISK_SIZE 0' : 'OLLAMA_KV_CACHE_DISK_SIZE=0'}</code>
      </div>
    </Show>
  </>
}
