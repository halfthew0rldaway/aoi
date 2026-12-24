"""Isolated, modular, reversible MiniSkydive integration for Friday / AOI."""
from .configuration.flags import MiniSkydiveFlags, load_flags

__all__ = ["MiniSkydiveFlags", "load_flags"]
