/**
 * State.jsx — VIS-05: gramática común de estados para paneles (vacío, cargando, parcial, bloqueado, error, recuperado).
 * Cada estado dice QUÉ pasa (título), POR QUÉ (causa) y QUÉ HACER (acción). Mismo marcado que el `.mac-empty` que ya
 * usaban los paneles, así 1.0/1.1 se ven igual; `inline` usa la variante compacta `.pj-empty` de las listas.
 * Las causas pasan por `publicCause`: sin rutas, trazas ni identificadores internos.
 */
import { Show } from 'solid-js'
import { t } from '../stores/i18n'
import { publicCause } from '../services/statecause.js'
import Icon from './Icon'

export { publicCause }

export const STATES = ['empty', 'loading', 'partial', 'blocked', 'error', 'recovered']

const ROLE = { error: 'alert', blocked: 'alert' }

export function StateView(props) {
  const kind = () => props.kind || 'empty'
  const title = () => props.title ?? t('state.' + kind())
  // Variantes con el marcado que ya tenían los avisos de los paneles (mismo aspecto en 1.0/1.1):
  //   banner → aviso de franja (`.banner.banner-warn`), p. ej. «Ollama no está en marcha»
  //   card   → tarjeta centrada (`.card`), p. ej. «ningún especialista activo»
  if (props.variant === 'banner') {
    return (
      <div class="banner banner-warn state-view" data-state={kind()} role={ROLE[kind()] || 'status'}>
        <span class="state-b-ico" aria-hidden="true">{props.icon ?? <Icon name="warning" size={16} />}</span>
        <div>
          <div class="state-b-title">{title()}</div>
          <Show when={props.cause || props.children}><div class="state-b-cause">{props.cause ? publicCause(props.cause) : null}{props.children}</div></Show>
          <Show when={props.action}><button class="btn btn-ghost state-act" onClick={props.action.onClick}>{props.action.label}</button></Show>
        </div>
      </div>
    )
  }
  if (props.variant === 'card') {
    return (
      <div class="card state-view state-card" data-state={kind()} role={ROLE[kind()] || 'status'}>
        <div class="state-c-title">{title()}</div>
        <Show when={props.cause}><div class="state-c-cause">{publicCause(props.cause)}</div></Show>
        <Show when={props.action}><button class="btn btn-primary state-act" onClick={props.action.onClick}>{props.action.label}</button></Show>
      </div>
    )
  }
  if (props.inline) {
    return (
      <div class="pj-empty state-view" data-state={kind()} role={ROLE[kind()] || 'status'}>
        {title()}
        <Show when={props.cause}><span class="state-cause"> · {publicCause(props.cause)}</span></Show>
        <Show when={props.action}><button class="btn-ghost state-act" onClick={props.action.onClick}>{props.action.label}</button></Show>
      </div>
    )
  }
  return (
    <div class="mac-empty state-view" data-state={kind()} role={ROLE[kind()] || 'status'} aria-busy={kind() === 'loading' ? 'true' : undefined}
         aria-label={kind() === 'loading' ? title() : undefined}>
      <Show when={kind() === 'loading'} fallback={
        <>
          {props.icon}
          <h2 class="state-heading">{title()}</h2>
          <Show when={props.cause}><p>{publicCause(props.cause)}</p></Show>
          <Show when={props.action}>
            <button class={props.action.class || 'cust-add'} onClick={props.action.onClick}>{props.action.icon}{props.action.label}</button>
          </Show>
          {props.children}
        </>
      }>
        <div class="spin state-spin" aria-hidden="true" />
      </Show>
    </div>
  )
}

export const StateEmpty = (p) => <StateView {...p} kind="empty" />
export const StateLoading = (p) => <StateView {...p} kind="loading" />
export const StatePartial = (p) => <StateView {...p} kind="partial" />
export const StateBlocked = (p) => <StateView {...p} kind="blocked" />
export const StateError = (p) => <StateView {...p} kind="error" />
export const StateRecovered = (p) => <StateView {...p} kind="recovered" />
