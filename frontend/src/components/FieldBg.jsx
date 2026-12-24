import { onCleanup, onMount } from 'solid-js'
import { CELL, FRAG, GLYPHS, TRAIL_MAX, VERT, fieldSpec, fieldStops, loopPhase, trailPush, trailUniform } from '../services/field'
import { clientLog } from '../services/clientlog'

// «Andromeda Field»: el fondo animado de 1.2 (services/field.js). Un lienzo WebGL2 a 60 fps como máximo, quieto con
// «reducir movimiento» o animaciones apagadas, en pausa con la ventana oculta. Si no hay WebGL2 o el contexto se pierde,
// avisa con onFail() y queda el degradado estático (.a2-static) que ya se pintó debajo.
const FPS = 60

function glyphAtlas(cw, ch, scale) {
  const c = document.createElement('canvas')
  const W = Math.round(cw * scale), H = Math.round(ch * scale)
  c.width = W * GLYPHS.length; c.height = H
  const x = c.getContext('2d')
  x.fillStyle = '#000'; x.fillRect(0, 0, c.width, c.height)
  x.fillStyle = '#fff'; x.textAlign = 'center'; x.textBaseline = 'middle'
  x.font = `${Math.round(H * 0.72)}px ui-monospace, "SF Mono", Menlo, Consolas, monospace`
  GLYPHS.forEach((g, i) => x.fillText(g, i * W + W / 2, H / 2 + 0.5))
  return c
}

export default function FieldBg(props) {
  let canvas
  onMount(() => {
    const fail = (why) => { document.body.classList.remove('field-on'); try { clientLog('fondo · field', why, {}, 'warn') } catch { /* nada */ } props.onFail?.(why) }
    const gl = canvas.getContext('webgl2', { antialias: false, alpha: false, depth: false, stencil: false,
                                             premultipliedAlpha: false, preserveDrawingBuffer: false, powerPreference: 'low-power' })
    if (!gl) return fail('sin WebGL2')
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || 'shader'); return s }
    let prog
    try {
      prog = gl.createProgram()
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG))
      gl.linkProgram(prog)
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog) || 'link')
    } catch (e) { return fail('shader: ' + String(e?.message || e).slice(0, 200)) }
    gl.useProgram(prog)
    const buf = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buf)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
    const loc = gl.getAttribLocation(prog, 'p')
    gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0)
    const U = (n) => gl.getUniformLocation(prog, n)
    const u = { lens: U('uLens'), res: U('uRes'), scale: U('uScale'), phase: U('uPhase'), frame: U('uFrame'), style: U('uStyle'), light: U('uLight'),
                detail: U('uDetail'), stops: U('uStops'), trail: U('uTrail'), trailN: U('uTrailN'),
                glyphs: U('uGlyphs'), cell: U('uCell') }

    // Atlas de caracteres (estilo ASCII): se rehace si cambia la escala
    const tex = gl.createTexture()
    let atlasScale = 0
    const ensureAtlas = (scale) => {
      if (Math.abs(scale - atlasScale) < 0.01) return
      atlasScale = scale
      const a = glyphAtlas(CELL.ascii[0], CELL.ascii[1], scale)
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, a)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    }

    // Estela del cursor (solo los estilos que la usan la leen)
    let trail = []
    const t0 = performance.now()
    const onMove = (e) => { trail = trailPush(trail, e.clientX, e.clientY, (performance.now() - t0) / 1000) }
    addEventListener('pointermove', onMove, { passive: true })

    const trailBuf = new Float32Array(TRAIL_MAX * 4)
    let t = 0, last = performance.now(), lastDraw = 0, raf = 0, frame = 0, prevKey = '', dead = false
    let lens, box=[0,0,0,0], dirty=true, checked=-Infinity, trackUntil=0
    const invalidate=()=>{dirty=true}
    const trackLayout=e=>{
      if(lens && e.target.contains?.(lens)) trackUntil=performance.now()+600
    }
    const events=['transitionrun','animationstart','transitionend','animationend']
    events.forEach(name=>document.addEventListener(name,trackLayout,true))
    const observer=new ResizeObserver(invalidate)
    addEventListener('resize',invalidate)
    const updateLens=(now)=>{
      if (!dirty && now>trackUntil && now-checked<120) return
      checked=now
      const el=lens?.isConnected ? lens : document.querySelector('.compose5')
      if(el!==lens){ observer.disconnect(); lens=el; if(el) observer.observe(el);dirty=true }
      dirty=false
      const r=lens?.getBoundingClientRect()
      const next=r?[r.left,r.top,r.width,r.height]:[0,0,0,0]
      if(next.every((x,i)=>x===box[i])) return
      trackUntil=now+180
      box=next
      prevKey='invalid'
    }
    const draw = (env) => {
      gl.uniform4fv(u.lens,document.body.classList.contains('reduce-transparency')?[0,0,0,0]:box)
      const spec = fieldSpec(env.style)
      const dpr = Math.min(devicePixelRatio || 1, 2)
      const q = spec.q * (env.quality === 'low' ? 0.6 : env.quality === 'balanced' ? 0.85 : 1)
      const scale = Math.max(0.5, dpr * q)
      const W = Math.round(innerWidth * scale), H = Math.round(innerHeight * scale)
      if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H }
      gl.viewport(0, 0, W, H)
      gl.uniform2f(u.res, innerWidth, innerHeight); gl.uniform1f(u.scale, W / innerWidth)
      gl.uniform1f(u.phase, loopPhase(t, spec.period)); gl.uniform1f(u.frame, frame % 997)
      gl.uniform1i(u.style, spec.code); gl.uniform1f(u.light, env.light ? 1 : 0)
      gl.uniform1f(u.detail, env.detail)
      gl.uniform3fv(u.stops, new Float32Array(env.stops.flat()))
      const tr = spec.trail && !env.still ? trailUniform(trail, (performance.now() - t0) / 1000, trailBuf) : { data: trailBuf.fill(0), n: 0 }
      gl.uniform4fv(u.trail, tr.data); gl.uniform1i(u.trailN, tr.n)
      if (spec.id === 'ascii') ensureAtlas(W / innerWidth)
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex); gl.uniform1i(u.glyphs, 0)
      gl.uniform2f(u.cell, CELL.ascii[0], CELL.ascii[1])
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    }
    const readEnv = () => {
      const body = document.body
      const reduce = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches
      const light = body.classList.contains('theme-light')
      const mono = body.classList.contains('incognito')
      return {
        style: props.style, light, quality: props.quality?.() || 'auto',
        detail: props.detail?.() ?? 1, speed: Math.min(2, Math.max(0.2, props.speed?.() ?? 1)),
        stops: fieldStops(props.hues?.(), light ? 'light' : 'dark', mono),
        still: body.classList.contains('no-anim') || !!reduce,
        hidden: body.classList.contains('app-hidden') || document.hidden,
      }
    }
    const tick = (now) => {
      raf = requestAnimationFrame(tick)
      if (dead) return
      const dt = Math.min(0.25, (now - last) / 1000); last = now
      const env = readEnv()
      if (env.hidden) return
      const moving = !env.still
      if (moving) t += dt * env.speed
      if (now - lastDraw < 1000 / FPS - 1) return
      updateLens(now)
      // Quieto: solo se repinta si cambia algo (tamaño, tema, estilo)
      const key = moving ? '' : JSON.stringify([innerWidth, innerHeight, env.style, env.light, env.stops, env.detail, env.quality, document.body.classList.contains("reduce-transparency")])
      if (!moving && key === prevKey) return
      prevKey = key; lastDraw = now; frame++
      draw(env)
      if (frame === 1) { canvas.classList.add('on'); document.body.classList.add('field-on') }
    }
    const onLost = (e) => { e.preventDefault?.(); dead = true; fail('contexto WebGL perdido') }
    canvas.addEventListener('webglcontextlost', onLost)
    raf = requestAnimationFrame(tick)
    onCleanup(() => {
      events.forEach(name=>document.removeEventListener(name,trackLayout,true))
      observer.disconnect(); removeEventListener('resize',invalidate)
      cancelAnimationFrame(raf); document.body.classList.remove('field-on'); removeEventListener('pointermove', onMove)
      canvas.removeEventListener('webglcontextlost', onLost)
      try { gl.deleteTexture(tex); gl.deleteBuffer(buf); gl.deleteProgram(prog) } catch { /* nada */ }
    })
  })
  return <canvas ref={canvas} class="a2-field" data-style={props.style} aria-hidden="true" />
}
