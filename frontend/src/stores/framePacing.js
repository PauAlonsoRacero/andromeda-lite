import { createSignal } from 'solid-js'

// Solo se guarda la última muestra. La frecuencia objetivo no es una medición.
export const [lastSample, setLastSample] = createSignal(null)
