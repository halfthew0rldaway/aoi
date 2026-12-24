"""Bridge integration entrypoint for AOI FastAPI."""
from .router import MiniSkydiveRuntime, build_miniskydive_router

__all__ = ["MiniSkydiveRuntime", "build_miniskydive_router"]
