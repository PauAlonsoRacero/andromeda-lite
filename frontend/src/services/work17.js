export function familyOf(m) {
  const name=String(m.family || m.name || m.id || '').toLowerCase().split('/').pop().split(':')[0]
  return name.replace(/[-_.]?(?:v?\d+(?:\.\d+)*[bm]?|large|small|base|instruct|latest|medium)(?=-|$)/g,'').replace(/[-_ ]+/g,' ').trim()||name
}
export const topicLines = raw => [...new Set(raw.split(/\n+|;\s+/).map(s=>s.trim().replace(/^(?:[-*•]|\d+[.)])\s+/,'')).filter(Boolean))]
