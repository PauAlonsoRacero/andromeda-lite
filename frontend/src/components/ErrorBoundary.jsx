import { t as t17 } from './../stores/i18n.js'
import { ErrorBoundary as SolidErrorBoundary } from 'solid-js'
import './ErrorBoundary.css'

/** ErrorBoundary de Solid con fallback que permite reintentar sin perder el resto del arbol.
 *  Texto neutro bilingue (sin claves i18n nuevas). `name` solo sirve para el registro en consola. */
export function describeError(err) {
  try { return String((err && (err.message || err.stack)) || err || 'Error').slice(0, 400) } catch { return 'Error' }
}

export function renderFallback(err, reset, name = 'app') {
  try { console.error('[ErrorBoundary:' + name + ']', err) } catch { /* sin consola */ }
  return (
    <div role="alert" class="eb-fallback">
      <strong>{t17('errorboundary.interface_error_ui')}</strong>
      <code class="eb-detail">{describeError(err)}</code>
      <button type="button" onClick={() => reset()} class="eb-btn">{t17('errorboundary.retry_ui')}</button>
      <button type="button" onClick={() => location.reload()} class="eb-btn">{t17('errorboundary.reload_ui')}</button>
    </div>
  )
}

export default function ErrorBoundary(props) {
  return <SolidErrorBoundary fallback={(err, reset) => renderFallback(err, reset, props.name)}>{props.children}</SolidErrorBoundary>
}
