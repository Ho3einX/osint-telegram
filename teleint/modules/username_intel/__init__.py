"""Module B: username intelligence."""

from teleint.modules.username_intel.plugin import UsernameIntelPlugin
from teleint.modules.username_intel.variations import generate_variations, normalize

__all__ = ["UsernameIntelPlugin", "generate_variations", "normalize"]
