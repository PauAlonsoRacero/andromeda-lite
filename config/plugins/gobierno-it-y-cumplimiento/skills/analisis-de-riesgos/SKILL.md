---
name: analisis-de-riesgos
description: "Realiza un análisis de riesgos de seguridad de la información o de continuidad: inventario de activos, amenazas, vulnerabilidades, probabilidad e impacto, riesgo inherente y residual, tratamiento (mitigar, transferir, evitar o aceptar) y propietario del riesgo. Úsala cuando pidan un análisis de riesgos, un mapa de calor, un registro de riesgos de TI o la valoración de amenazas sobre activos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Análisis de riesgos de TI"
  andromeda-triggers: "análisis de riesgos riesgos de ti activos amenazas vulnerabilidades magerit iso 27005 riesgo inherente riesgo residual mapa de calor matriz de riesgos tratamiento del riesgo aceptación del riesgo propietario del riesgo valoración de activos risk assessment risk treatment heat map anàlisi de riscos"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Método cualitativo reproducible para seguridad y continuidad; sustituye cifras inventadas por escalas declaradas. Los inventarios se leen en local con `read_file`.

1. **Alcance y criterios**: sistema o proceso analizado, escalas de probabilidad y de impacto (1 a 5, con ejemplos) y nivel de riesgo aceptable aprobado por la dirección.
2. **Activos**: información, servicios, aplicaciones, infraestructura y personas; propietario y valor para el negocio (confidencialidad, integridad y disponibilidad).
3. **Amenazas y vulnerabilidades**: por activo, las amenazas creíbles (error humano, fallo, malware, acceso indebido, proveedor) y las debilidades que las hacen posibles.
4. **Riesgo inherente**: probabilidad por impacto, sin controles.
5. **Controles existentes** y riesgo residual.
6. **Tratamiento**: mitigar, transferir (seguro, contrato), evitar o aceptar; acción, responsable, plazo y coste estimado.
7. **Revisión**: periodicidad y disparadores (cambio, incidente, auditoría).
8. Entrega con `write_file` el registro de riesgos y el mapa de calor.

## Ejemplo
Activo: base de datos de clientes; amenaza: acceso indebido por credenciales robadas; probabilidad 4, impacto 5, inherente 20; control: MFA parcial; residual 12 (alto); tratamiento: mitigar con MFA obligatorio, responsable: jefe de sistemas, plazo: 45 días.

## Cuándo no usarla
Para riesgos de un proyecto (registro de riesgos de proyecto), una auditoría o un incidente en curso.

## Formato de salida
Registro: id | activo | amenaza | P | I | inherente | control | residual | tratamiento | responsable | plazo, más un mapa de calor 5x5.

## Verificación
Las escalas están definidas, cada riesgo alto tiene tratamiento con responsable y fecha y se declaran los supuestos y qué se aceptó.
