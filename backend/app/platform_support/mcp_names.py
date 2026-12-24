"""Identificadores de prompts compartidos por MCP y el catálogo de comandos."""

import re


def command_name(server_id: str, prompt: str) -> str:
    """Nombre de comando «/…» único y sin colisión con integrados y skills: mcp__<servidor>__<prompt> (solo [a-z0-9_-])."""
    slug = lambda s: re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40] or "x"    # noqa: E731
    return f"mcp__{slug(server_id)}__{slug(prompt)}"
