/** envcontext.js — lo que el marco ofrece a cada entorno: huecos para sus herramientas, avisos y la petición a Andromeda. */
import { createContext, useContext } from 'solid-js'

export const EnvContext = createContext(null)
export const useEnv = () => useContext(EnvContext)
