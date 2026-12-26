"""Traversal classification, path coordinates, and controlled-descent stopping rules."""

from mappingtools.traversal.context import PathContext
from mappingtools.traversal.modes import (
    TraversalMode,
    TraversalModeRegistry,
    _is_traversal_class_instance,
    _is_traversal_iterable,
    _is_traversal_mapping,
    _require_class_type,
    traversal_mode,
)
from mappingtools.traversal.rules import ANY, PathRule, StopPredicate, StopRule

__all__ = [
    'ANY',
    'PathContext',
    'PathRule',
    'StopPredicate',
    'StopRule',
    'TraversalMode',
    'TraversalModeRegistry',
    'traversal_mode',
]
