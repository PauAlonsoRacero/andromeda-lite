/** CommitmentCard.jsx — NEW-42: lo que se aprueba al aprobar un compromiso con terceros (enviar, publicar, pagar, reservar,
 * presupuestar): clase, destinatarios, importe y texto EXACTO, sin recortar. Cualquier cambio en ellos invalida la aprobación. */
import { For, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { commitRows } from '../services/policyrules.js'
import { shortFp } from '../services/approvalcard.js'

export default function CommitmentCard(props) {
  return (
    <div class="cmt-card" data-testid="commitment-card" data-kind={props.c?.kind}>
      <div class="cmt-head">{t('commit.title')}<span class="apc-risk" data-risk="commitment">{t('commit.risk')}</span></div>
      <dl class="apc-rows">
        <For each={commitRows(props.c)}>{(r) => (
          <div class="apc-row" classList={{ warn: r.warn }} data-row={r.id}>
            <dt>{t(r.label)}</dt>
            <dd><pre>{r.tv ? t(r.value) : r.value}</pre></dd>
          </div>
        )}</For>
      </dl>
      <Show when={props.c?.fingerprint}><p class="apc-fp">{t('ag.card_fp')}: <code>{shortFp(props.c.fingerprint)}</code></p></Show>
    </div>
  )
}
