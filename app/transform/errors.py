"""Errors shared by the mapping, calculation and reference-table modules."""
from __future__ import annotations


class MappingError(ValueError):
    """A mapping rule could not be applied to this message (the message fails at stage 'mapping')."""
