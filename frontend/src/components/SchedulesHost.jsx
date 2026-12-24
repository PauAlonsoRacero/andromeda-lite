/** SchedulesHost.jsx — abre la ventana de tareas programadas desde cualquier sitio con `openSchedules()`; la ventana se carga al abrirla. */
import { createSignal, lazy, onCleanup, onMount, Show, Suspense } from 'solid-js'
import ErrorBoundary from './ErrorBoundary.jsx'
const SchedulesDialog = lazy(() => import('./SchedulesDialog.jsx'))
const [open, setOpen] = createSignal(false)
export const openSchedules = () => setOpen(true)

export default function SchedulesHost() {
  const close = () => setOpen(false)
  onMount(() => window.addEventListener('andromeda:go-chat', close))
  onCleanup(() => window.removeEventListener('andromeda:go-chat', close))
  return <Show when={open()}><ErrorBoundary name="schedules"><Suspense fallback={null}><SchedulesDialog onClose={close} /></Suspense></ErrorBoundary></Show>
}
