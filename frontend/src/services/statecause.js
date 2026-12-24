/** VIS-05: quita de un mensaje lo que no debe ver el usuario: rutas, trazas de pila, nombres de excepción y textos larguísimos. */
export function publicCause(s) {
  if (s == null) return ''
  let x = String(s)
  x = x.split(/\n\s*(?:Traceback|at\s|File ")/)[0]
  x = x.replace(/(?:[A-Za-z]:)?(?:[\\/][\w.@ -]+){2,}/g, '…')          // rutas de archivo
  x = x.replace(/\b[A-Z][A-Za-z]+(?:Error|Exception):\s*/g, '')         // «ValueError: »
  x = x.replace(/\s+/g, ' ').trim()
  return x.length > 180 ? x.slice(0, 177) + '…' : x
}
