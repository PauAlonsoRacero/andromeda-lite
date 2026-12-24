/** UI4 · Luz ambiental en cinco estilos. Se conservan los identificadores de los cuatro estilos previos. */
export const FIELD_STYLES = [
  { id: 'dusk', code: 0, q: .60, trail: false, period: 84 },
  { id: 'relief', code: 1, q: .55, trail: false, period: 110 },
  { id: 'halftone', code: 2, q: .65, trail: false, period: 82 },
  { id: 'ascii', code: 3, q: .80, trail: true, period: 96 },
  { id: 'ink', code: 4, q: .55, trail: false, period: 120 },
]
export const FIELD_IDS = FIELD_STYLES.map(s => s.id)
export const DEFAULT_FIELD = 'dusk'
export const fieldSpec = (id) => FIELD_STYLES.find(s => s.id === id) || FIELD_STYLES[0]

// Los ids de los fondos antiguos pasan al nuevo más parecido (nadie se queda sin fondo al actualizar)
export const LEGACY_FIELD = {
  bands: 'dusk', orbs: 'dusk', aurora: 'dusk', mesh: 'dusk', nebula: 'dusk', lava: 'dusk', fluted: 'dusk',
  waves: 'relief', ripples: 'dusk', chroma: 'dusk', stars: 'halftone',
}
export const normalizeField = (id) => (FIELD_IDS.includes(id) ? id : (LEGACY_FIELD[id] || DEFAULT_FIELD))

// Caracteres del estilo ASCII, de «vacío» a «lleno» (como la web de Codex: rampa de densidad en monoespaciada)
export const GLYPHS = [' ', '.', '·', ':', '-', '~', '=', '+', '*', '%', '#']
export const CELL = { ascii: [8, 14], halftone: 12 }

// ── Color: OKLCH → sRGB ──────────────────────────────────────────────────────────────────────────────────────────────
const clamp01 = (x) => Math.min(1, Math.max(0, x))

export function oklchToLinear([L, C, h]) {
  const a = C * Math.cos((h * Math.PI) / 180), b = C * Math.sin((h * Math.PI) / 180)
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b
  const s_ = L - 0.0894841775 * a - 1.2914855480 * b
  const l = l_ ** 3, m = m_ ** 3, s = s_ ** 3
  return [
    clamp01(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s),
    clamp01(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s),
    clamp01(-0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s),
  ]
}
const toGamma = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055)
const toLinear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
export const linearToHex = (rgb) => '#' + rgb.map(c => Math.round(clamp01(toGamma(c)) * 255).toString(16).padStart(2, '0')).join('')

export function hexToOklch(hex) {
  const h = String(hex || '').replace('#', '')
  const n = parseInt(h.length === 3 ? h.split('').map(c => c + c).join('') : h, 16)
  if (!Number.isFinite(n)) return null
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map(v => toLinear(v / 255))
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  const L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
  const A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
  return [L, Math.hypot(A, B), ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360]
}

// Tono por el arco corto (250 → 45 pasa por 330, ciruela; nunca por el gris del centro)
export function hueLerp(a, b, t) {
  let d = ((b - a + 540) % 360) - 180
  return (a + d * t + 360) % 360
}

// Tonos de la colorimetría de Andromeda (capturas del 16-dic): pizarra 250 · ciruela 318 · cobre 48
export const ANDROMEDA_HUES = [250, 318, 48]

// Rampas de luminosidad/croma por modo. El centro mantiene croma: así el degradado no se apaga a gris.
const RAMP = {
  dark:  { L: [0.300, 0.262, 0.285, 0.330, 0.415], C: [0.058, 0.052, 0.060, 0.082, 0.108] },
  light: { L: [0.945, 0.925, 0.915, 0.905, 0.890], C: [0.022, 0.026, 0.032, 0.040, 0.052] },
}

/**
 * Cinco paradas (arriba → abajo) en sRGB lineal. `hues` = [arriba, centro, abajo]; mode 'dark' | 'light'.
 * mono = incógnito (sin croma).
 */
export function fieldStops(hues = ANDROMEDA_HUES, mode = 'dark', mono = false) {
  const R = RAMP[mode] || RAMP.dark
  const [h0, h1, h2] = hues
  const out = []
  for (let i = 0; i < 5; i++) {
    const t = i / 4
    const h = t <= 0.5 ? hueLerp(h0, h1, t * 2) : hueLerp(h1, h2, (t - 0.5) * 2)
    out.push(oklchToLinear([R.L[i], mono ? 0 : R.C[i] * .52, h]))
  }
  return out
}

/** Tonos a partir de los tres colores del tema (orbes: [abajo, centro, arriba], como el tema de Andromeda). */
export function huesFromTheme(themeId, colors) {
  if (themeId === 'andromeda' || !Array.isArray(colors) || colors.length < 3) return ANDROMEDA_HUES
  const hs = [colors[2], colors[1], colors[0]].map(c => hexToOklch(c))
  if (hs.some(x => !x)) return ANDROMEDA_HUES
  // Un color casi gris no tiene tono fiable: se toma el del vecino
  const pick = (i) => (hs[i][1] > 0.02 ? hs[i][2] : hs[(i + 1) % 3][1] > 0.02 ? hs[(i + 1) % 3][2] : ANDROMEDA_HUES[i])
  return [pick(0), pick(1), pick(2)]
}

/** Mismas paradas como CSS (oklch), para el fondo estático de la primera pintura y el respaldo sin WebGL2. */
export function cssGradient(hues = ANDROMEDA_HUES, mode = 'dark', mono = false) {
  const R = RAMP[mode] || RAMP.dark
  const [h0, h1, h2] = hues
  const stops = []
  for (let i = 0; i < 5; i++) {
    const t = i / 4
    const h = t <= 0.5 ? hueLerp(h0, h1, t * 2) : hueLerp(h1, h2, (t - 0.5) * 2)
    stops.push(`oklch(${R.L[i].toFixed(3)} ${(mono ? 0 : R.C[i] * .52).toFixed(3)} ${h.toFixed(1)}) ${t * 100}%`)
  }
  return `linear-gradient(180deg in oklch, ${stops.join(', ')})`
}

// ── Estela del cursor ────────────────────────────────────────────────────────────────────────────────────────────────
export const TRAIL_MAX = 24
export const TRAIL_LIFE = 1.4   // s: lo que tardan los caracteres revueltos en volver a su sitio
export const TRAIL_STEP = 10    // px entre puntos

/** Añade un punto si el cursor se movió lo bastante; devuelve la lista nueva (máx. TRAIL_MAX, más nuevo al final). */
export function trailPush(list, x, y, now) {
  const last = list[list.length - 1]
  if (last && Math.hypot(x - last.x, y - last.y) < TRAIL_STEP && now - last.t < 0.12) return list
  const next = list.filter(p => now - p.t < TRAIL_LIFE)
  next.push({ x, y, t: now })
  return next.length > TRAIL_MAX ? next.slice(next.length - TRAIL_MAX) : next
}

/** Empaqueta la estela para el shader: vec4(x, y, edad, fuerza) por punto, en píxeles CSS. */
export function trailUniform(list, now, out = new Float32Array(TRAIL_MAX * 4)) {
  out.fill(0)
  let n = 0
  for (const p of list) {
    const age = now - p.t
    if (age < 0 || age >= TRAIL_LIFE) continue
    out.set([p.x, p.y, age, 1 - age / TRAIL_LIFE], n * 4)
    n++
    if (n >= TRAIL_MAX) break
  }
  return { data: out, n }
}

/** Fase del bucle (0…2π) para un tiempo t (s) y un periodo; speed escala el tiempo sin romper el bucle. */
export const loopPhase = (t, period) => (((t / period) % 1) + 1) % 1 * Math.PI * 2

// ── Shaders ──────────────────────────────────────────────────────────────────────────────────────────────────────────
export const VERT = `#version 300 es
in vec2 p;
void main() { gl_Position = vec4(p, 0.0, 1.0); }
`

export const FRAG = `#version 300 es
precision highp float;
out vec4 o;
uniform vec2 uRes;            // píxeles CSS
uniform float uScale;         // píxeles del lienzo por píxel CSS
uniform float uPhase;         // 0…2π, bucle perfecto
uniform float uFrame;         // nº de fotograma (grano, caracteres revueltos)
uniform int uStyle;
uniform float uLight;         // 1 = tema claro
uniform float uDetail;        // intensidad del dibujo (0.4…1.4)
uniform vec3 uStops[5];       // sRGB lineal, arriba → abajo
uniform vec4 uTrail[${TRAIL_MAX}];
uniform int uTrailN;
uniform sampler2D uGlyphs;    // atlas 1×N de caracteres (ASCII)
uniform vec2 uCell;           // celda ASCII en píxeles CSS

const float TAU = 6.28318530718;

// Ruido simplex 2D (Ashima Arts, MIT)
vec3 perm(vec3 x) { return mod(((x * 34.0) + 1.0) * x, 289.0); }
float snoise(vec2 v) {
  const vec4 C = vec4(0.211324865405187, 0.366025403784439, -0.577350269189626, 0.024390243902439);
  vec2 i = floor(v + dot(v, C.yy));
  vec2 x0 = v - i + dot(i, C.xx);
  vec2 i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
  vec4 x12 = x0.xyxy + C.xxzz; x12.xy -= i1;
  i = mod(i, 289.0);
  vec3 p = perm(perm(i.y + vec3(0.0, i1.y, 1.0)) + i.x + vec3(0.0, i1.x, 1.0));
  vec3 m = max(0.5 - vec3(dot(x0, x0), dot(x12.xy, x12.xy), dot(x12.zw, x12.zw)), 0.0);
  m = m * m; m = m * m;
  vec3 x = 2.0 * fract(p * C.www) - 1.0;
  vec3 h = abs(x) - 0.5;
  vec3 a0 = x - floor(x + 0.5);
  m *= 1.79284291400159 - 0.85373472095314 * (a0 * a0 + h * h);
  vec3 g; g.x = a0.x * x0.x + h.x * x0.y; g.yz = a0.yz * x12.xz + h.yz * x12.yw;
  return 130.0 * dot(m, g);
}
// Cada octava recorre un círculo con k vueltas enteras por bucle: el último fotograma empalma con el primero
vec2 orbit(float r, float k, float off) { return r * vec2(cos(uPhase * k + off), sin(uPhase * k + off)); }
float flow(vec2 p) {
  float v = 0.0;
  v += 0.60 * snoise(p * 1.0 + orbit(0.50, 1.0, 0.0));
  v += 0.28 * snoise(p * 2.0 + orbit(0.40, 2.0, 1.7) + 7.3);
  v += 0.12 * snoise(p * 3.9 + orbit(0.30, 3.0, 3.1) - 2.9);
  return v;   // ≈ -1…1
}
// Deformación del dominio (el color «se vierte» en vez de desplazarse): suave, grande y lenta
vec2 warp(vec2 q) {
  return q + 0.38 * vec2(snoise(q * 0.8 + orbit(0.6, 1.0, 0.4) + 1.7), snoise(q * 0.8 + orbit(0.6, 1.0, 2.2) - 4.1));
}
float hash(vec2 p) { p = fract(p * vec2(443.897, 441.423)); p += dot(p, p.yx + 19.19); return fract((p.x + p.y) * p.x); }

vec3 ramp(float t) {
  t = clamp(t, 0.0, 1.0) * 4.0;
  float i = floor(min(t, 3.999)); float f = t - i;
  f = f * f * (3.0 - 2.0 * f);
  vec3 a = uStops[0], b = uStops[1];
  if (i == 1.0) { a = uStops[1]; b = uStops[2]; }
  else if (i == 2.0) { a = uStops[2]; b = uStops[3]; }
  else if (i == 3.0) { a = uStops[3]; b = uStops[4]; }
  return mix(a, b, f);
}
vec3 lift(vec3 c, float k) { return mix(c, vec3(1.0), k); }

// El «paisaje» común: los tres colores de Andromeda vertiéndose despacio (pizarra arriba, ciruela, cobre abajo)
float baseT(vec2 uv, float aspect) {
  vec2 q = warp(vec2(uv.x * aspect, uv.y) * 0.9 + 3.0);
  return uv.y * 0.86 + 0.07 + 0.17 * flow(q * 0.75);
}
vec3 pools(vec2 uv, float aspect) {
  // Tres masas de luz que recorren arcos (acción secundaria): fría arriba, ciruela al centro, cobre abajo
  vec2 s = vec2(aspect, 1.0);
  vec2 a = vec2(0.22, 0.16) + vec2(0.10 * cos(uPhase), 0.05 * sin(uPhase));
  vec2 b = vec2(0.62, 0.50) + vec2(0.16 * sin(uPhase + 1.2), 0.08 * cos(uPhase + 1.2));
  vec2 c = vec2(0.80, 0.90) + vec2(0.12 * cos(uPhase + 2.4), 0.04 * sin(uPhase + 2.4));
  float ga = exp(-dot((uv - a) * s, (uv - a) * s) * 2.6);
  float gb = exp(-dot((uv - b) * s, (uv - b) * s) * 3.4);
  float gc = exp(-dot((uv - c) * s, (uv - c) * s) * 2.4);
  return uStops[0] * ga * 0.42 + uStops[2] * gb * 0.30 + uStops[4] * gc * 0.62;
}
// Zona de lectura: el dibujo se retira del centro (donde va el chat) y vive en los bordes y abajo
float calm(vec2 uv, float aspect) {
  vec2 d = (uv - vec2(0.56, 0.44)) * vec2(aspect * 0.9, 1.0);
  return 0.22 + 0.78 * smoothstep(0.18, 0.62, length(d));
}

float trailField(vec2 px, float radius) {
  float f = 0.0;
  for (int i = 0; i < ${TRAIL_MAX}; i++) {
    if (i >= uTrailN) break;
    vec4 t = uTrail[i];
    float d = length(px - t.xy);
    f = max(f, t.w * exp(-d * d / (radius * radius)));
  }
  return f;
}

float sdRound(vec2 p, vec2 b, float r) { vec2 q = abs(p) - b + r; return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r; }

uniform vec4 uLens;
vec3 scene(vec2 uv) {
  vec2 p=uv-.5;
  float edge=smoothstep(.15,.64,length(p*vec2(1.05,1.)));
  float time=sin(uPhase);
  float x=uv.x+.055*time;
  float y=uv.y+.04*cos(uPhase);
  float t=.49+.46*p.y+.19*p.x;
  float glow=0.;
  if(uStyle==0){
    float arc=length((vec2(x,y)-vec2(.02,1.28))*vec2(.86,1.));
    glow=.46*exp(-10.*abs(arc-.77))+.23*exp(-9.*distance(vec2(x,y),vec2(.95,.12)));
    t+=.23*cos(3.2*x+2.6*y+time*.45);
  } else if(uStyle==1){
    float horizon=y-.66-.07*sin(3.*x+uPhase);
    t=.28+.64*smoothstep(-.25,.25,horizon);
    glow=.5*exp(-14.*abs(horizon))+.09*exp(-140.*abs(horizon));
  } else if(uStyle==2){
    float fold=5.*x-4.*y+sin(5.*y+uPhase)*.75;
    t+=.2*sin(fold);glow=.36*pow(.5+.5*cos(fold*2.),5.);
  } else if(uStyle==3){
    vec2 grid=uv*uRes/62.;
    vec2 cell=floor(grid);
    float h=hash(cell);
    vec2 pos=fract(grid)-(.2+.6*vec2(h,hash(cell+7.)));
    float lum=smoothstep(.57,.98,h);
    glow=lum*(.14*exp(-length(pos)*10.)+.95*(1.-smoothstep(.006,.026,length(pos))))*(.7+.3*sin(uPhase+32.*h));
    glow+=trailField(uv*uRes,92.)*.3;
  } else {
    float plume=snoise(uv*1.65+vec2(.15*time,.18*cos(uPhase)));
    t=.36+.23*plume+.16*p.x;glow=.22*smoothstep(-.2,.65,plume);
  }
  vec3 base=mix(ramp(.47),ramp(clamp(t,0.,1.)),.24+.76*edge);
  return base+mix(vec3(.092,.099,.12),vec3(-.085),uLight)*glow*edge*uDetail;
}

void main(){
  vec2 px=vec2(gl_FragCoord.x,uRes.y*uScale-gl_FragCoord.y)/uScale;
  vec2 uv=px/uRes;
  vec3 c=scene(uv);
  if(uLens.z>0.){
    vec2 halfSize=uLens.zw*.5;
    vec2 local=px-uLens.xy-halfSize;
    float dist=sdRound(local,halfSize,26.);
    if(dist<0. && dist> -22.){
      vec2 n=normalize(local-clamp(local,26.-halfSize,halfSize-26.)+vec2(.0001));
      float bend=1.-smoothstep(0.,22.,-dist);
      vec2 offset=n*bend*35./uRes;
      vec3 original=c;
      c=scene(uv-offset);
      c.r=scene(uv-offset*1.12).r;
      c.b=scene(uv-offset*.88).b;
      c=mix(original,c,smoothstep(0.,5.,-dist));
    }
  }
  o=vec4(pow(max(c,vec3(0.)),vec3(1./2.2))+(hash(gl_FragCoord.xy)-.5)*.009,1.);
}
`
