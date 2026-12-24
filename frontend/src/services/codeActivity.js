// Cada sesión cuenta una vez según la fecha local de creación. El mediodía evita
// saltos al cambiar el horario de verano. Los años con 54 semanas usan una columna extra.
export function codeActivity(sessions, year) {
  const first = new Date(year, 0, 1, 12)
  const offset = (first.getDay() + 6) % 7
  const days = []
  const byDate = new Map()
  for (let i = 0; i < 366; i++) {
    const date = new Date(year, 0, i + 1, 12)
    if (date.getFullYear() !== year) break
    const day = { index: i, date, count: 0, column: Math.floor((offset + i) / 7), row: (offset + i) % 7 }
    days.push(day)
    byDate.set(date.toDateString(), day)
  }
  let total = 0
  for (const session of sessions) {
    if (session.kind !== 'code' || session.incognito || !session.createdAt) continue
    const day = byDate.get(new Date(session.createdAt).toDateString())
    if (day) { day.count++; total++ }
  }
  const counts = days.map(day => day.count).filter(Boolean).sort((a,b) => a - b)
  const limits = [0.25, 0.5, 0.75].map(q => counts[Math.ceil(counts.length * q) - 1])
  for (const day of days) {
    day.level = day.count ? 1 + limits.filter(limit => day.count > limit).length : 0
  }
  return { days, total, columns: days.at(-1).column + 1 }
}
