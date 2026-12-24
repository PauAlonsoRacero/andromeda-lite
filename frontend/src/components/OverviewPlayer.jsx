/** OverviewPlayer.jsx — mini reproductor flotante del resumen en audio (1.3). */
import { Show } from 'solid-js'
import { Portal } from 'solid-js/web'
import { overview, closeOverview, togglePause, skip } from '../stores/overview.js'
import { t } from '../stores/i18n.js'
import Icon from './Icon'

export default function OverviewPlayer() {
  return (
    <Show when={overview()}>
      {(o) => (
        <Portal>
          <section class="ov-player" role="region" aria-label={t('ov.title')} aria-live="polite">
            <div class="ov-top">
              <span class="ov-ico" aria-hidden="true"><Icon name="headphones" size={16} /></span>
              <b>{t('ov.title')}</b>
              <Show when={o().phase === 'play' || o().phase === 'done'}><span class="ov-count">{o().phase === 'done' ? t('ov.done') : `${o().turn}/${o().total}`}</span></Show>
              <button class="ov-x" onClick={closeOverview} aria-label={t('ov.close')}>✕</button>
            </div>
            <Show when={o().phase === 'loading'}><div class="ov-line"><span class="ov-dots" aria-hidden="true"><i /><i /><i /></span> {t('ov.loading')}</div></Show>
            <Show when={o().phase === 'error'}><div class="ov-line err" role="alert">{o().error}</div></Show>
            <Show when={o().phase === 'play'}>
              <div class="ov-line"><span class={`ov-who who-${o().who}`}>{o().who}</span> {o().text}</div>
              <div class="ov-ctl">
                <button onClick={() => skip(-1)} aria-label={t('ov.prev')}>⏮</button>
                <button class="main" onClick={togglePause} aria-label={o().paused ? t('ov.resume') : t('ov.pause')}>{o().paused ? '▶' : '⏸'}</button>
                <button onClick={() => skip(1)} aria-label={t('ov.next')}>⏭</button>
              </div>
            </Show>
          </section>
        </Portal>
      )}
    </Show>
  )
}
