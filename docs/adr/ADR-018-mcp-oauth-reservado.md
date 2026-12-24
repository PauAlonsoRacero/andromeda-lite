# ADR-018 — `mcp/oauth.py` queda reservado (no activo)

Estado: aceptada (3-dic-2026, auditoría de seguridad #10).

Contexto: `backend/app/mcp/oauth.py` (NEW-107) implementa la cadena de confianza OAuth (PRM/AS metadata, PKCE S256, `state`, `iss`, `resource`
RFC 8707, no passthrough) pero ningún módulo de producción lo importa (`grep -rn "mcp.oauth" backend` solo da el propio módulo; lo usan tests).
Los conectores remotos se ejecutan con `mcp-remote` (versión fija, stdio) y es ese proceso quien hace el OAuth.

Decisión: no cablearlo ahora. Cablearlo exige un flujo de UI (consentimiento por owner/servidor/cliente, callback loopback, almacén de tokens)
que no está decidido; inventarlo sin él sería superficie nueva sin probar. Queda documentado como RESERVADO en el docstring del módulo.

Consecuencias: NEW-107 no cuenta como control activo; los remotos heredan la cadena de suministro y el OAuth de `mcp-remote`. Reactivar =
nuevo ADR con el flujo de UI, el punto de integración y tests de extremo a extremo.
