"""E14. El código vive en app.context.engine: `core` no puede depender de `mcp` ni de `context` (tests/test_layer_dependencies.py)."""
import sys

from app.context import engine as _implementation

sys.modules[__name__] = _implementation
