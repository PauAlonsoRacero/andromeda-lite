// Historial efímero del editor. No se serializa ni se envía al modelo.
export function addDraft(history, instruction, before, after) {
  if (typeof after !== 'string' || before === after) return history
  return [{ instruction, before, after }, ...history].slice(0, 8)
}
