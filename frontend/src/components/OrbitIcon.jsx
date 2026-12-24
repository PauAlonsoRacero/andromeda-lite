// Un elemento por trazo: MorphIcon los transforma de un nivel a otro (parejas en services/iconMorph.js).
export const ICON_STROKES = {
  low: ['M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z', 'M17 3v6', 'M14 6h6'],
  mid: ['M6 13a7 7 0 1 1 2 4', 'M5 11C-6 22 17 16 22 8c1-2-2-2-4-2', 'M9 18a7 7 0 0 0 10-6'],
  high: ['M12 2l2.4 7.6L22 12l-7.6 2.4L12 22l-2.4-7.6L2 12l7.6-2.4Z', 'M19 2v4', 'M17 4h4'],
  // Galaxia: núcleo, dos brazos simétricos y dos estrellas
  ultra: ['M12 9.6a2.4 2.4 0 1 0 0 4.8a2.4 2.4 0 0 0 0-4.8Z', 'M8 9.4C9.8 5.6 16 5 18.8 8.6c2.4 3.2.6 7.6-3.6 8.8', 'M16 14.6C14.2 18.4 8 19 5.2 15.4 2.8 12.2 4.6 7.8 8.8 6.6',
    'M19.5 19v2.4', 'M18.3 20.2h2.4', 'M4.5 2.6V5', 'M3.3 3.8h2.4'],
  // Chip de memoria: potencia automática según la VRAM
  auto: ['M8.5 6.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-7a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Z', 'M10.5 10.5h3v3h-3z',
    'M9.5 3v3.5M14.5 3v3.5M9.5 17.5V21M14.5 17.5V21M3 9.5h3.5M3 14.5h3.5M17.5 9.5H21M17.5 14.5H21'],
}
export default function OrbitIcon(p) {
  return <svg class="orbit-level" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d={(ICON_STROKES[p.level] || ICON_STROKES.auto).join('')} /></svg>
}
