/** apng.js — une fotogramas PNG del mismo tamaño en un PNG animado. Sin dependencias: solo se reordenan los bloques del formato. */
const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0 } return t })()
const crc = (b) => { let c = 0xffffffff; for (const v of b) c = CRC[(c ^ v) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0 }
const SIG = [137, 80, 78, 71, 13, 10, 26, 10]

function chunk(type, data) {
  const out = new Uint8Array(12 + data.length), dv = new DataView(out.buffer)
  dv.setUint32(0, data.length)
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i)
  out.set(data, 8)
  dv.setUint32(8 + data.length, crc(out.subarray(4, 8 + data.length)))
  return out
}
export function readChunks(png) {
  if (SIG.some((v, i) => png[i] !== v)) throw new Error('no es un PNG')
  const dv = new DataView(png.buffer, png.byteOffset, png.byteLength), out = []
  for (let p = 8; p + 12 <= png.length;) {
    const n = dv.getUint32(p)
    out.push({ type: String.fromCharCode(...png.subarray(p + 4, p + 8)), data: png.subarray(p + 8, p + 8 + n) })
    p += 12 + n
  }
  return out
}

/** `frames`: Uint8Array de cada PNG. `fps` fijo. → Uint8Array del APNG (bucle infinito si `loop`). */
export function makeApng(frames, fps, loop = true) {
  const all = frames.map(readChunks), head = all[0].find(c => c.type === 'IHDR').data
  const dv = new DataView(head.buffer, head.byteOffset), w = dv.getUint32(0), h = dv.getUint32(4)
  const parts = [new Uint8Array(SIG), chunk('IHDR', head)]
  const actl = new DataView(new ArrayBuffer(8)); actl.setUint32(0, frames.length); actl.setUint32(4, loop ? 0 : 1)
  parts.push(chunk('acTL', new Uint8Array(actl.buffer)))
  for (const c of all[0]) if (!['IHDR', 'IDAT', 'IEND'].includes(c.type)) parts.push(chunk(c.type, c.data))
  let seq = 0
  all.forEach((cs, i) => {
    const mine = cs.find(c => c.type === 'IHDR').data
    if (mine.length !== head.length || mine.some((v, k) => v !== head[k])) throw new Error('los fotogramas no tienen el mismo formato')
    const f = new DataView(new ArrayBuffer(26))
    f.setUint32(0, seq++); f.setUint32(4, w); f.setUint32(8, h); f.setUint16(20, 1); f.setUint16(22, fps)
    parts.push(chunk('fcTL', new Uint8Array(f.buffer)))
    for (const c of cs) if (c.type === 'IDAT') {
      if (!i) { parts.push(chunk('IDAT', c.data)); continue }
      const d = new Uint8Array(4 + c.data.length)
      new DataView(d.buffer).setUint32(0, seq++); d.set(c.data, 4)
      parts.push(chunk('fdAT', d))
    }
  })
  parts.push(chunk('IEND', new Uint8Array(0)))
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0))
  let p = 0
  for (const b of parts) { out.set(b, p); p += b.length }
  return out
}
