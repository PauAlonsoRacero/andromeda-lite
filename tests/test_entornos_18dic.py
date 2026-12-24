import pytest

from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.artifacts.tools import register_artifact_tools


@pytest.mark.parametrize("name", ["artifact_read", "artifact_patch", "artifact_export", "artifact_check", "artifact_create"])
def test_scoped_artifact_rejects_other_targets(name):
    registry = ToolRegistry()
    register_artifact_tools(registry)
    ctx = ToolContext(workspace=None, extra={"artifact_scope": "actual"})
    with pytest.raises(ToolError, match="artefacto abierto"):
        registry.call(name, {"id": "otro"}, ctx)
