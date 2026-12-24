// P64: medidor de contexto (origen del conteo, modelo, ventana efectiva, entrada estimada, reserva de salida, instante).
import { For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { meter } from '../services/contextMeter.js'

export default function ContextMeter(props) {
  const m = () => meter(props.context, { currentModel: props.currentModel, currentNumCtx: props.currentNumCtx })
  return (
    <div class="context-meter" data-status={m().status}>
      <Show when={m().status !== 'unknown'} fallback={<span>{t('ctx.unknown')}</span>}>
        <meter min="0" max="1" low="0.7" high="0.85" optimum="0.3" value={m().ratio} aria-label={t('ctx.title')} />
        <span> {t('ctx.estimated')}: {m().input.toLocaleString()} / {(m().window - m().reserve_output).toLocaleString()} ({t('ctx.reserve')} {m().reserve_output.toLocaleString()}) · {m().model}</span>
        <Show when={m().evaluated != null}><span> · {t('ctx.evaluated')}: {m().evaluated.toLocaleString()}</span></Show>
        <Show when={m().warn}><span class="ctx-warn"> · {t('ctx.warn.' + m().warn)}</span></Show>
      </Show>
      {/* HAR-02: composición por capa (instrucciones, skills, memoria, RAG, web, herramientas, historial) */}
      <Show when={props.context?.report?.num_ctx}>
        {(() => {
          const r = () => props.context.report
          return (
            <div class="ctx-layers" role="img" aria-label={t('ctx.layers')}>
              <div class="ctx-layers-bar">
                <For each={r().layers.filter(l => l.tokens > 0)}>{(l) => (
                  <span class={`ctx-layer ctx-layer-${l.layer}`} classList={{ trimmed: l.trimmed }}
                        style={`width:${Math.max(0.5, (l.tokens / r().num_ctx) * 100)}%`}
                        title={`${t('ctx.layer.' + l.layer)}: ${l.tokens.toLocaleString()}${l.budget ? ' / ' + l.budget.toLocaleString() : ''}${l.trimmed ? ' · ' + t('ctx.trimmed') : ''}`} />
                )}</For>
              </div>
              <Show when={r().trimmed.length}>
                <span class="ctx-warn">{t('ctx.trimmed')}: {r().trimmed.map(x => t('ctx.layer.' + x)).join(', ')}</span>
              </Show>
            </div>
          )
        })()}
      </Show>
    </div>
  )
}
