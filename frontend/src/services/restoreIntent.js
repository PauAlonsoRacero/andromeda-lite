// Se exige una orden completa. Nunca interpretar citas, negaciones ni preguntas.
const requests = [
  /^(?:recupera|vuelve a|retoma|restaura|dejalo)(?:me)? (?:la version anterior|lo de antes|como estaba|el estado anterior|la version de antes)$/,
  /^(?:recupera|restaura|torna a) (?:la versio anterior|com estava|l'estat anterior)$/,
  /^(?:restore|recover|go back to|revert to) (?:the )?(?:previous version|previous state|how it was)$/,
  /^(?:restaure|retablis|reviens a) (?:la version precedente|l'etat precedent)$/,
  /^(?:stelle die vorherige version wieder her|zur vorherigen version zuruckkehren)$/,
  /^(?:恢复上一个版本|恢复到上一版本|恢复之前的版本|还原到之前的状态)$/,
]
export function restoreIntent(value) {
  const cmd=String(value||'').trim().normalize('NFD').replace(/\p{M}/gu,'').toLowerCase()
    .replace(/[’]/g,"'").replace(/\s+/g,' ').replace(/^(?:por favor,? |please,? )/,'').replace(/[, ]+(?:por favor|please)[.!]?$/,'').replace(/[.!。！]$/,'')
  return ['/undo','/restaurar','/restore'].includes(cmd)||requests.some(pattern=>pattern.test(cmd))
}
