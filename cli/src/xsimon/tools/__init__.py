"""Tool package (read + Phase 4 mutation tools)."""

__all__ = ["ToolRegistry", "default_registry"]


def __getattr__(name: str):
    if name in {"ToolRegistry", "default_registry"}:
        from xsimon.tools.registry import ToolRegistry, default_registry

        return ToolRegistry if name == "ToolRegistry" else default_registry
    raise AttributeError(name)
