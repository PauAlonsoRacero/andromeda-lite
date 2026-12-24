/**
 * pixelShader.js — dibuja un instante del barrido de píxeles (ver pixelWipe.js) con WebGL2.
 *
 * Todos los píxeles miden lo mismo: crecen al llegar el frente, recorren la rampa de color según su edad y se encogen hasta
 * desaparecer, de modo que el borde se afina solo. Cada uno lleva un degradado leve; encima, unos pocos destellos y un halo.
 * Un solo contexto para toda la app: cada barrido copia el resultado a su lienzo, así varios a la vez no agotan los del navegador.
 */
import { hexToOklch, linearToHex, oklchToLinear } from './field.js'

const VERT = `#version 300 es
void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.-1.,0.,1.);}`

const FRAG = `#version 300 es
precision highp float;precision highp int;
uniform vec2 uSize,uPad,uDir;uniform float uHeight,uScale,uFront,uTime,uCell,uBand,uLight;uniform uint uSeed;uniform vec3 uRamp[5];
out vec4 o;
float rnd(vec2 c,uint k){uvec2 v=uvec2(ivec2(c)+4096);uint h=(v.x*1597334677u)^(v.y*3812015801u)^(k*2654435769u)^uSeed;h=(h^(h>>16))*0x7feb352du;h=(h^(h>>15))*0x846ca68bu;return float((h^(h>>16))>>8)/16777216.;}
float along(vec2 p){vec2 q=p-uSize*.5;return dot(q,uDir)/(abs(uSize.x*uDir.x)+abs(uSize.y*uDir.y))+.5;}
float age(vec2 p){return (uFront-along(p))/uBand;}
vec3 ramp(float t){t=clamp(t,0.,1.)*4.;vec3 c=uRamp[0];for(int i=0;i<4;i++)c=mix(c,uRamp[i+1],smoothstep(0.,1.,t-float(i)));return c;}
void main(){
  vec2 px=vec2(gl_FragCoord.x,uHeight-gl_FragCoord.y)/uScale-uPad;
  vec2 gap=max(max(-px,px-uSize),0.);float outside=length(gap);
  vec4 acc=vec4(0.);
  // Luz suave que acompaña al frente
  float lit=age(px)-.3,wave=lit/(lit<0.?.2:.34),haze=exp(-wave*wave)*exp(-outside/5.)*mix(.2,.12,uLight);
  acc=vec4(ramp(age(px)*.9)*haze,haze*mix(.55,1.,uLight));
  // Píxel
  if(outside<=0.){
    float s=uCell;vec2 id=floor(px/s);
    vec2 mid=(id+.5)*s,q=(px-mid)/s;uint k=uint(s*16.);
    float n=rnd(id,3u+k),m=rnd(id,4u+k),d=age(mid)-(n-.5)*.42;
    if(d>0.&&d<1.){
      float grow=smoothstep(0.,.34,d),die=smoothstep(.46,1.,d);
      float half_=.5*grow*(1.-die),aa=.5/(s*uScale);
      vec2 e=1.-smoothstep(half_-aa,half_+aa,abs(q));float cover=e.x*e.y;
      if(half_>.47)cover=1.;
      float hue=d+(n-.5)*.05+dot(q,vec2(.05,.04)),shift=.03;
      vec3 c=vec3(ramp(hue+shift).r,ramp(hue).g,ramp(hue-shift).b);          // canales desfasados
      c*=1.+dot(q,vec2(-.14,-.2))*(1.-.5*uLight);                            // degradado dentro del píxel
      float flash=exp(-d*7.)*.8+.22*pow(max(0.,sin(uTime*16.+n*40.)),18.)*(1.-d);// nace encendido y algunos vuelven a brillar
      c=mix(c,mix(vec3(1.),uRamp[0],uLight),clamp(flash,0.,1.)*.85);
      float a=cover*smoothstep(0.,.2,d)*(1.-die*die)*mix(.86,1.,m);
      acc=vec4(clamp(c,0.,1.)*a,a)+acc*(1.-a);
    }
  }
  // Destellos en cruz sobre píxeles recién nacidos; unos pocos aparecen cuando el frente ya ha pasado
  float g=uCell*6.;vec2 home=floor(px/g);
  for(int y=-1;y<=1;y++)for(int x=-1;x<=1;x++){
    vec2 c=home+vec2(x,y);float r=rnd(c,11u);if(r>.26)continue;
    vec2 at=(floor(vec2(rnd(c,12u),rnd(c,13u))*6.)+.5)*uCell+c*g;
    if(any(lessThan(at,vec2(1.)))||any(greaterThan(at,uSize-1.)))continue;
    float late=step(r,.08)*(.55+rnd(c,14u)*.5),d=age(at)-late-rnd(c,15u)*.3;if(d<=0.||d>.7)continue;
    float pulse=smoothstep(0.,.07,d)*exp(-d*4.)*1.7*mix(1.,.6,step(.01,late)),big=mix(.55,1.25,rnd(c,16u));
    vec2 v=abs(px-at);float l=uCell*1.5*big*(.5+pulse);
    float f=(exp(-dot(v,v)/(2.4*big))*1.1+exp(-v.x/l-v.y*v.y*2.2)*.75+exp(-v.y/l-v.x*v.x*2.2)*.75+exp(-length(v)/(l*.8))*.28)*pulse;
    f=min(f,1.)*exp(-outside/5.);
    vec3 tint=mix(ramp(d*1.2+.12),mix(vec3(1.),uRamp[1],uLight),smoothstep(.25,.9,f));
    acc.rgb=tint*f+acc.rgb*(1.-f*mix(.35,1.,uLight));acc.a=max(acc.a,f*mix(.8,1.,uLight));
  }
  acc*=1.-smoothstep(.9,1.,uTime);
  o=vec4(min(acc.rgb,vec3(1.)),clamp(max(acc.a,max(acc.r,max(acc.g,acc.b))*.6),0.,1.));
}`

const clamp01 = (x) => Math.max(0, Math.min(1, x))
const hexToRgb = (hex) => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)

/** Rampa por edad del píxel, desde el acento: hielo → azul claro → acento → ciruela → rosa. Colores 0–1 en sRGB. */
export function wipeRamp(hex, light = false) {
  const [L, C, h] = hexToOklch(hex), c = Math.max(C, .035)
  return [
    light ? [.80, Math.min(.13, c), h - 52] : [.965, Math.min(.05, c), h - 52],
    [light ? .70 : .83, Math.min(.14, c), h - 34],
    [clamp01(L), c, h],
    [light ? .62 : .70, Math.min(.16, c), h + 32],
    [light ? .72 : .82, Math.min(.10, c), h + 74],
  ].map(stop => hexToRgb(linearToHex(oklchToLinear(stop))))
}

let shared                                        // undefined = sin probar · null = este equipo no puede
function open() {
  const canvas = document.createElement('canvas')
  const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false })
  if (!gl) return null
  const program = gl.createProgram()
  for (const [type, source] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
    const shader = gl.createShader(type)
    gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader)
  }
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.getExtension('WEBGL_lose_context')?.loseContext()
    return null
  }
  gl.useProgram(program)
  gl.bindVertexArray(gl.createVertexArray())
  const at = Object.fromEntries(['uSize', 'uPad', 'uDir', 'uHeight', 'uScale', 'uFront', 'uTime', 'uCell', 'uBand', 'uLight', 'uSeed', 'uRamp']
    .map(name => [name, gl.getUniformLocation(program, name)]))
  canvas.addEventListener('webglcontextlost', () => { shared = undefined }, { once: true })
  return { canvas, gl, at }
}

/** Pinta en `ctx` (2D). → false si no hay WebGL2: quien llama dibuja su versión sencilla. */
export function paintWipe(ctx, { w, h, pad, scale, front, time, cell, band, dir, seed, ramp, light }) {
  if (shared === undefined) shared = open()
  if (!shared || shared.gl.isContextLost()) return false
  const { canvas, gl, at } = shared, W = ctx.canvas.width, H = ctx.canvas.height
  if (canvas.width < W) canvas.width = W
  if (canvas.height < H) canvas.height = H
  gl.viewport(0, 0, W, H)
  gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT)
  gl.uniform2f(at.uSize, w, h); gl.uniform2f(at.uPad, pad.left, pad.top); gl.uniform2f(at.uDir, dir[0], dir[1])
  gl.uniform1f(at.uHeight, H); gl.uniform1f(at.uScale, scale); gl.uniform1f(at.uFront, front); gl.uniform1f(at.uTime, time)
  gl.uniform1f(at.uCell, cell); gl.uniform1f(at.uBand, band); gl.uniform1f(at.uLight, light ? 1 : 0); gl.uniform1ui(at.uSeed, seed >>> 0)
  gl.uniform3fv(at.uRamp, ramp.flat())
  gl.drawArrays(gl.TRIANGLES, 0, 3)
  ctx.clearRect(0, 0, W, H)
  ctx.drawImage(canvas, 0, canvas.height - H, W, H, 0, 0, W, H)
  return true
}
