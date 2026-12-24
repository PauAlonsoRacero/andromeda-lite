export function groupTitle(rows, index, first = 0) {
  const title = rows[index]?.group
  return title && (index === first || title !== rows[index - 1]?.group) ? title : ''
}

export function previewStyle(preview) {
  return preview?.fontFamily ? { 'font-family': preview.fontFamily } : {}
}
