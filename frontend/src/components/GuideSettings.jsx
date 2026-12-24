/**
 * GuideSettings.jsx — «Qué puede hacer Andromeda» (§4.16-7 + UI-06): tareas con ejemplos que se pueden probar con un clic,
 * lo que necesita cada una, su límite real y un buscador. Los datos de cada tarea están en services/guidetasks.json y se prueban
 * en tests/test_v10_ui06_guia.py (la herramienta que usa cada ejemplo existe y funciona). No promete nada que no esté.
 */
import { For, Show, createSignal, createEffect } from 'solid-js'
import { t } from '../stores/i18n.js'
import { setPendingPrompt } from '../stores/chat.js'
import { guideFocus, setGuideFocus } from '../stores/guidefocus.js'
import { filtrar } from '../services/guide.js'
import data from '../services/guidetasks.json'

const EXAMPLES = [
  { id: 'ex1', prompt: 'guide.ex1_p' },     // el prompt se puede probar con un clic
  { id: 'ex2' },                            // necesita un archivo adjunto: solo se explica
  { id: 'ex3' },                            // necesita un proyecto con documentos: solo se explica
]
const LIMITS = ['l1', 'l2', 'l3', 'l4', 'l5']

export default function GuideSettings(props) {
  const [q, setQ] = createSignal('')
  const probar = (key) => { setPendingPrompt(t(key)); props.onClose?.() }
  const ir = (tab) => { if (tab === 'chat') window.dispatchEvent(new CustomEvent('andromeda:go-chat')); else window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: tab })) }
  const tareas = () => {
    const f = guideFocus()
    const l = filtrar(data.tasks, q(), t)
    return f ? [...l.filter(k => k.id === f), ...l.filter(k => k.id !== f)] : l
  }
  // al llegar desde un «?» la tarea pedida se ve arriba y resaltada; al cerrar la guía se olvida
  createEffect(() => { if (guideFocus()) setQ('') })
  return (
    <div class="panel-page" style="max-width:760px">
      <h3 class="section-title">{t('guide.title')}</h3>
      <p class="section-sub">{t('guide.sub')}</p>
      <For each={EXAMPLES}>{(e) => (
        <div class="sheet-card">
          <b>{t(`guide.${e.id}_t`)}</b>
          <span class="guide-d">{t(`guide.${e.id}_d`)}</span>
          {e.prompt && <div class="sheet-actions"><button class="btn btn-glass" onClick={() => probar(e.prompt)}>{t('guide.try')}</button></div>}
        </div>
      )}</For>

      <h4 class="section-title guide-gap">{t('guide2.tasks_t')}</h4>
      <input type="search" class="guide-search" value={q()} placeholder={t('guide2.search')} aria-label={t('guide2.search')} onInput={(e) => { setQ(e.target.value); setGuideFocus('') }} />
      <Show when={tareas().length} fallback={<p class="section-sub" role="status">{t('guide2.none')}</p>}>
        <For each={tareas()}>{(k) => (
          <div class={`sheet-card guide-task${guideFocus() === k.id ? ' focus' : ''}`} data-task={k.id}>
            <b>{t(`guide2.${k.id}_t`)}</b>
            <span class="guide-d">{t(`guide2.${k.id}_d`)}</span>
            <span class="guide-needs" data-needs={k.needs}>{t(`guide2.needs_${k.needs}`)}</span>
            <span class="guide-limit"><b>{t('guide2.limit')}:</b> {t(`guide2.${k.id}_l`)}</span>
            <div class="sheet-actions">
              {k.prompt && <button class="btn btn-glass" onClick={() => probar(`guide2.${k.id}_p`)}>{t('guide.try')}</button>}
              {k.tab !== 'chat' && <button class="btn btn-glass" onClick={() => ir(k.tab)}>{t(`guide2.go_${k.tab}`)}</button>}
            </div>
          </div>
        )}</For>
      </Show>

      <h4 class="section-title guide-gap">{t('guide.limits_t')}</h4>
      <ul class="guide-list">
        <For each={LIMITS}>{(k) => <li>{t(`guide.${k}`)}</li>}</For>
      </ul>
    </div>
  )
}
