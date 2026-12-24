/** skillchip.js — ECO-02: texto explicable del chip «Skill usada» (puro). */
export function whyKey(skill) {
  return skill?.reason === 'explicit' ? 'skill.why_explicit' : 'skill.why_match'
}
export const termsText = (skill) => (Array.isArray(skill?.terms) ? skill.terms.slice(0, 6).join(', ') : '')
/** Cuerpo del POST /api/skills/exclusions para «no usar en esta conversación». */
export const excludeBody = (convId, skillId) => ({ scope: 'session:' + String(convId || 'agent').replace(/[^\w.-]/g, '_').slice(0, 80), skill: skillId, excluded: true })
