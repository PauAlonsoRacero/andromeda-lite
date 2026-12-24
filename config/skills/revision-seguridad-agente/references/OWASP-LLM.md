# Riesgos OWASP para aplicaciones con LLM (resumen aplicado a Andromeda)

| Riesgo | Qué mirar en Andromeda |
|---|---|
| LLM01 Inyección de prompt | Todo contenido externo pasa por `core/pi_probe.probe` y va delimitado con nonce; nunca en system. |
| LLM02 Salida insegura | El texto del modelo se renderiza sanitizado (sin HTML crudo); los bloques de acción pasan por permisos. |
| LLM05 Cadena de suministro | Servidores MCP y skills importadas: revisión, huella y descripciones saneadas (`mcp/gateway.py`). |
| LLM06 Divulgación de datos | Sin `os.environ` en hijos; secretos fuera del contexto; incógnito no guarda nada. |
| LLM07 Plugins inseguros | Herramientas con anotaciones (solo lectura, destructiva, red) y nivel 3 (guard) para lo arriesgado. |
| LLM08 Autonomía excesiva | Pipeline de permisos de 4 niveles; 3 denegaciones seguidas paran el bucle. |
| LLM10 Consumo sin límite | Topes de iteraciones, tokens por resultado y tiempo por herramienta. |
