// Navegación a un proyecto concreto desde fuera del panel de Proyectos (p. ej. al pulsar el nombre del proyecto en la barra superior).
import { createSignal } from 'solid-js'
export const [requestedProject, requestProject] = createSignal(null)
