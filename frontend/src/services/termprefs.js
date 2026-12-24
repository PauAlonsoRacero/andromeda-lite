/** termprefs.js — PANE-02: preferencias del terminal, validadas (puro). */
export const TERM_DEFAULTS = Object.freeze({ cursor: 'block', blink: true, copyOnSelect: false, scrollback: 5000 })
export function pickTerminalPrefs(raw) {
  const r = raw && typeof raw === 'object' ? raw : {}
  const sb = Math.round(Number(r.scrollback))
  return {
    cursor: ['block', 'bar', 'underline'].includes(r.cursor) ? r.cursor : TERM_DEFAULTS.cursor,
    blink: typeof r.blink === 'boolean' ? r.blink : TERM_DEFAULTS.blink,
    copyOnSelect: typeof r.copyOnSelect === 'boolean' ? r.copyOnSelect : TERM_DEFAULTS.copyOnSelect,
    scrollback: Number.isFinite(sb) ? Math.min(100000, Math.max(500, sb)) : TERM_DEFAULTS.scrollback,
  }
}

/** UI-B: espera antes de reconectar tras perder el socket (0,5 s, 1 s, 2 s… hasta 10 s). Tras 6 intentos se deja al botón. */
export const reconnectDelay = (n) => (n >= 6 ? null : Math.min(10000, 500 * 2 ** Math.max(0, n)))

/** UI-B: tema del terminal coherente con la app: fondo, texto, cursor y selección salen de los tokens CSS (`--bg-1`, `--text`…). */
export function termTheme(getVar) {
  const v = (k, d) => (String(getVar(k) || '').trim() || d)
  return {
    background: v('--bg-1', '#0b0d12'), foreground: v('--text', '#e6e8ee'), cursor: v('--accent', '#8ab4ff'),
    cursorAccent: v('--bg-1', '#0b0d12'), selectionBackground: v('--sel', 'rgba(138,180,255,.28)'),
    black: '#1b1e26', red: '#ff6b6b', green: '#5fd38d', yellow: '#f4c86a', blue: '#6aa8ff', magenta: '#c99bff', cyan: '#5fd3d3', white: '#d7dae0',
    brightBlack: '#5c6370', brightRed: '#ff8787', brightGreen: '#7ee2a8', brightYellow: '#ffd98a', brightBlue: '#8ab4ff', brightMagenta: '#dab6ff', brightCyan: '#86e6e6', brightWhite: '#ffffff',
  }
}
