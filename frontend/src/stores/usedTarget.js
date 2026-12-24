import { createSignal } from 'solid-js'

// Las pestañas son diferidas. La selección se consume al montar el destino.
export const [skillTarget, setSkillTarget] = createSignal(null)
export const [memoryTarget, setMemoryTarget] = createSignal(null)
