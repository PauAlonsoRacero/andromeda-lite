/**
 * expr.js — intérprete de fórmulas para las animaciones. Compila «A*sin(2*pi*f*t)» a una función sin `eval` ni `Function`:
 * solo números, variables declaradas, + - * / % ^, comparaciones, ?: y una lista cerrada de funciones.
 */
const FN = {
  sin: Math.sin, cos: Math.cos, tan: Math.tan, atan2: Math.atan2, exp: Math.exp, ln: Math.log, log10: Math.log10, sqrt: Math.sqrt, abs: Math.abs,
  min: Math.min, max: Math.max, floor: Math.floor, ceil: Math.ceil, round: Math.round, sign: Math.sign, pow: Math.pow,
  clamp: (v, a, b) => Math.min(b, Math.max(a, v)), mix: (a, b, k) => a + (b - a) * k,
  noise: (n, seed = 1) => { const v = Math.sin(n * 127.1 + seed * 311.7) * 43758.5453; return v - Math.floor(v) },     // determinista: misma entrada, mismo valor
}
const ARITY = { atan2: 2, pow: 2, clamp: 3, mix: 3, noise: [1, 2], min: [1, 6], max: [1, 6] }
const CONST = { pi: Math.PI, e: Math.E }
const MAX_CHARS = 300, MAX_DEPTH = 40

export class ExprError extends Error {}

export function compile(src, vars) {
  const s = String(src)
  if (s.length > MAX_CHARS) throw new ExprError('fórmula demasiado larga')
  const toks = []
  const re = /\s*(?:(\d+\.?\d*(?:e[+-]?\d+)?|\.\d+)|([a-z_][a-z0-9_]*)|(<=|>=|==|!=|[-+*/%^()<>?:,]))/giy
  while (re.lastIndex < s.length) {
    const at = re.lastIndex, m = re.exec(s)
    if (!m) { if (!s.slice(at).trim()) break; throw new ExprError(`símbolo no admitido en «${s.slice(at, at + 12)}»`) }
    toks.push(m[1] !== undefined ? { n: +m[1] } : m[2] !== undefined ? { id: m[2] } : { op: m[3] })
  }
  let i = 0, depth = 0
  const peek = (op) => toks[i]?.op === op
  const eat = (op) => { if (!peek(op)) throw new ExprError(`falta «${op}»`); i++ }
  const deep = (fn) => { if (++depth > MAX_DEPTH) throw new ExprError('fórmula demasiado anidada'); const r = fn(); depth--; return r }

  const ternary = () => deep(() => {
    const c = compare()
    if (!peek('?')) return c
    i++
    const a = ternary(); eat(':')
    const b = ternary()
    return (v) => (c(v) ? a(v) : b(v))
  })
  const compare = () => {
    const a = sum(), op = toks[i]?.op
    if (!['<', '>', '<=', '>=', '==', '!='].includes(op)) return a
    i++
    const b = sum()
    const f = { '<': (x, y) => x < y, '>': (x, y) => x > y, '<=': (x, y) => x <= y, '>=': (x, y) => x >= y, '==': (x, y) => x === y, '!=': (x, y) => x !== y }[op]
    return (v) => (f(a(v), b(v)) ? 1 : 0)
  }
  const chain = (next, ops) => () => {
    let a = next()
    while (ops[toks[i]?.op]) { const f = ops[toks[i++].op], l = a, r = next(); a = (v) => f(l(v), r(v)) }
    return a
  }
  const unary = () => deep(() => { if (peek('-')) { i++; const a = unary(); return (v) => -a(v) } if (peek('+')) { i++; return unary() } return power() })
  const power = () => { const a = atom(); if (!peek('^')) return a; i++; const b = unary(); return (v) => a(v) ** b(v) }
  const product = chain(unary, { '*': (x, y) => x * y, '/': (x, y) => x / y, '%': (x, y) => x - y * Math.floor(x / y) })
  const sum = chain(product, { '+': (x, y) => x + y, '-': (x, y) => x - y })
  const atom = () => {
    const k = toks[i++]
    if (!k) throw new ExprError('fórmula incompleta')
    if (k.n !== undefined) return () => k.n
    if (k.op === '(') { const a = ternary(); eat(')'); return a }
    if (k.id === undefined) throw new ExprError(`no se esperaba «${k.op}»`)
    if (peek('(')) {
      const f = Object.hasOwn(FN, k.id) ? FN[k.id] : null
      if (!f) throw new ExprError(`función desconocida «${k.id}»`)
      i++
      const args = []
      if (!peek(')')) { args.push(ternary()); while (peek(',')) { i++; args.push(ternary()) } }
      eat(')')
      const [lo, hi] = [ARITY[k.id] ?? 1].flat().length === 2 ? ARITY[k.id] : [ARITY[k.id] ?? 1, ARITY[k.id] ?? 1]
      if (args.length < lo || args.length > hi) throw new ExprError(`«${k.id}» lleva ${lo === hi ? lo : `${lo}-${hi}`} valores`)
      return (v) => f(...args.map(a => a(v)))
    }
    if (Object.hasOwn(CONST, k.id)) return () => CONST[k.id]
    if (!vars.has(k.id)) throw new ExprError(`variable desconocida «${k.id}»`)
    return (v) => v[k.id]
  }
  const f = ternary()
  if (i < toks.length) throw new ExprError('sobra texto en la fórmula')
  return f
}
