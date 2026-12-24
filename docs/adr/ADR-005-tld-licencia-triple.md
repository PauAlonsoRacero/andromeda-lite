# ADR-005 — `tld` (licencia triple MPL-1.1 / GPL-2.0 / LGPL-2.1+)

**Estado:** aceptada (v1.2.0)

## Contexto
`trafilatura` (extracción de texto de páginas web, §4.14/Fase I) depende de `courlan`, y éste de `tld`.
`tld` se distribuye bajo «MPL-1.1 **OR** GPL-2.0-only **OR** LGPL-2.1-or-later»: el receptor elige una.

## Decisión
Se **elige MPL-1.1**. No es copyleft fuerte: sólo afecta a los ficheros de `tld` si se modifican.
Andromeda no modifica `tld`; se instala tal cual desde PyPI. No se elige GPL.

## Obligaciones que asumimos
- No modificar `tld`. Si algún día se parchea, publicar los ficheros modificados bajo MPL-1.1.
- Mantener su aviso en `THIRD_PARTY_LICENSES.md` (generado) y su código fuente accesible (PyPI / repositorio del autor).

## Alternativa descartada
Prescindir de `trafilatura`: se perdería extracción de texto limpia y habría que escribir una peor.

> Esto es mi lectura de la licencia, no asesoría legal; conviene que lo revise quien publique el instalador.
