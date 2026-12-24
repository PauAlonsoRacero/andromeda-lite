/** SkillChip.jsx — ECO-02: «Skill usada: X» con el motivo de la activación y exclusión por conversación. */
import { createSignal, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { activeConvId } from '../stores/chat.js'
import { whyKey, termsText, excludeBody } from '../services/skillchip.js'

export default function SkillChip(props) {
  const [done, setDone] = createSignal(false)
  async function exclude() {
    const r = await fetch('/api/skills/exclusions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(excludeBody(activeConvId(), props.skill.id)) })
    if (r.ok) setDone(true)
  }
  return (
    <div class="skill-chip" data-testid="skill-chip" role="note">
      <span class="skill-chip-name">{t('skill.used')} <strong>{props.skill.id}</strong></span>
      <span class="skill-chip-why">{t(whyKey(props.skill))}<Show when={termsText(props.skill)}>{' · '}{termsText(props.skill)}</Show></span>
      <Show when={!done()} fallback={<span class="skill-chip-why" role="status">{t('skill.excluded_done')}</span>}>
        <button type="button" class="btn btn-glass btn-xs" data-testid="skill-exclude" onClick={exclude}>{t('skill.exclude')}</button>
      </Show>
    </div>
  )
}
