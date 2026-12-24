export function stackNotices(list, item) {
  return [...list.filter(x => x.text !== item.text || x.kind !== item.kind), item].slice(-3)
}

export function dismissGesture(dx, dy, elapsed) {
  const distance = Math.abs(dx)
  return distance > Math.abs(dy) && (distance >= 45 || (distance >= 12 && distance / Math.max(1, elapsed) >= .11))
}

const listeners = new Set()
export function onNotice(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
export function announceNotice({kind, text}) {
  for (const listener of listeners) listener({text, level: kind === 'error' ? 'assertive' : 'polite'})
}
