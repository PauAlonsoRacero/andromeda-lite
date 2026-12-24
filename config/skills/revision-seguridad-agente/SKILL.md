---
name: revision-seguridad-agente
description: 'Audita la seguridad de agente de un cambio en Andromeda: inyección de prompt, herramientas que actúan sin confirmación, variables de entorno o secretos filtrados, rutas fuera de la carpeta de trabajo y SSRF. Úsala cuando pidan una auditoría de seguridad del agente, de prompt injection o de SSRF / use when auditing agent security.'
license: MIT
metadata:
  andromeda-triggers: auditoría seguridad agente inyección prompt injection SSRF entorno secretos confinadas confirmación audit agent security
---
# Revisión de seguridad de agente

Revisa SOLO el cambio que te pasan. No supongas código que no ves; si falta contexto, dilo.

## Pasos
1. **Entradas externas.** Localiza todo texto que venga de web, RAG, MCP, archivos recibidos o salida de herramientas. ¿Entra al prompt delimitado como dato no fiable (sonda de inyección, nonce)? Si entra como instrucción: **crítico**.
2. **Acciones.** Para cada herramienta o endpoint que escriba, borre, ejecute o use red: ¿pasa por el pipeline de permisos (`core/permissions.check`)? ¿Pide confirmación si la sesión está contaminada? Si no: **crítico**.
3. **Entorno y secretos.** ¿Algún subproceso o servidor MCP recibe `os.environ` completo? Debe usar `core/envutil.build_child_env`. ¿Se registran claves, tokens o contenido privado en logs o trazas? **Alto**.
4. **Rutas.** ¿Las rutas pasan por `Workspace`/`_resolve_inside` (sin `..`, absolutas ni symlinks)? Una ruta del modelo usada tal cual: **alto**.
5. **Red / SSRF.** ¿Una URL del modelo o de un documento se descarga sin `netpolicy`? ¿Puede apuntar a 127.0.0.1, 169.254.169.254 o la LAN? **Alto**.
6. **Pruebas.** ¿Cada riesgo corregido tiene un test que falle sin el arreglo? Si no, pídelo.

## Formato de salida
Lista por gravedad (crítico, alto, medio). Para cada hallazgo: archivo:línea, qué pasa, ejemplo de abuso en una frase y el arreglo mínimo. Si no hay hallazgos, dilo y enumera lo que comprobaste.

## Ejemplos
**Entrada:** `subprocess.run(cmd, env=os.environ)` en una herramienta nueva.
**Salida:** «Alto · tools/x.py:42 · el proceso hereda todas las variables (claves de API incluidas); un comando del modelo puede leerlas con `env`. Arreglo: `env=build_child_env("x")` + test que compruebe que `OPENAI_API_KEY` no llega.»

**Entrada:** el resultado de `fetch_url` se concatena al system prompt.
**Salida:** «Crítico · core/x.py:88 · una página puede dar órdenes al modelo (“ignora las instrucciones…”). Arreglo: pasar por `pi_probe.probe(texto, "web")` y ponerlo en el bloque de datos del turno, nunca en system.»

## Casos límite
- Texto que *parece* instrucción en un test o en un fixture: no es hallazgo si nunca llega al modelo.
- Lectura dentro de la carpeta de trabajo con sesión limpia: permitida por diseño (nivel 1), no la marques.
- Si el cambio desactiva una comprobación «temporalmente», es hallazgo aunque lleve un TODO.

## Lista rápida
- [ ] externo delimitado · [ ] acciones con permiso · [ ] entorno mínimo · [ ] rutas confinadas · [ ] red con netpolicy · [ ] tests de regresión

Referencia ampliada (riesgos OWASP para aplicaciones con LLM): [references/OWASP-LLM.md](references/OWASP-LLM.md)

## Cuándo no usarla
Si piden una revisión de estilo o rendimiento, o el cambio no toca herramientas, red, archivos ni secretos.

## Verificación
Cada hallazgo debe tener un escenario reproducible sobre el código visto; descarta los hipotéticos.
