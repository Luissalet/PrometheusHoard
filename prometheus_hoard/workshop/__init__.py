"""Workshop mode: the Sparks without the language model, open to agents and heavy work. See docs/WORKSHOP.md."""

from .core import VERSION, Workshop
from .kinds import Kinds
from .tasks import Tasks

__all__ = ["Kinds", "Tasks", "VERSION", "Workshop"]
