# ADR-007: Skill portable sí; endpoint A2A no (NEW-40)

## Estado
Aceptada para Lite 1.2 (lote P2b). Revisable si se decide exponer Andromeda en red (ver NEW-48/NEW-54).

## Contexto
NEW-40 pide empaquetar una skill como agente portable y, **opcionalmente**, exponerla como endpoint de agente (A2A) con ficha
descriptiva. Andromeda Lite es local-first: el backend escucha en loopback, no hay TLS ni identidad de cliente para tráfico
entrante, y la ejecución de skills depende del bucle, los permisos y el sandbox del propio equipo.

## Decisión
1. **Paquete portable**: la skill se exporta como `.zip` con su carpeta y un `andromeda-plugin.json` en la raíz — el MISMO
   manifiesto de `packages.py`, extendido con `kind: "skill"`, `permissions` (tools, network/domains), `invocation`,
   `execution`, `network_rules`, `network_data`, `secrets` (solo NOMBRES), `requires.dependencies` y el bloque
   `integrity.files` (sha256 por archivo). Opcionalmente `signature` (Ed25519, NEW-60). Al importar se verifica antes de
   instalar; nada se ejecuta para inspeccionarlo; la skill entra con origen «importada» (sin red salvo lo declarado).
2. **Sin endpoint A2A en Lite**: no se añade servidor de agente ni ficha publicada. Exponer una skill a otros agentes
   requeriría abrir un puerto, autenticar a desconocidos y decidir qué aprobaciones aplican a peticiones remotas: eso es
   NEW-48 (servicio headless con TLS/origen) y no cabe limpio aquí.

## Consecuencias
- «Ejecutar en otro equipo con los mismos límites» = instalar el `.zip` en otro Andromeda: las restricciones viajan en el
  SKILL.md (que está dentro de `integrity.files`), así que no se pueden ampliar sin invalidar el paquete.
- Un paquete nunca lleva credenciales: la exportación se niega si un archivo parece contener una.
- Si más adelante se aprueba A2A, la ficha descriptiva puede generarse de `andromeda-plugin.json` sin cambiar el formato.
