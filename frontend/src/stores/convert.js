// Conversión de una conversación entre «chat» y «Code»: qué conversación está pendiente de confirmar en el diálogo.
import { createSignal } from 'solid-js'
export const [convertId, openConvert] = createSignal(null)
export const closeConvert = () => openConvert(null)
