"""Immutable, parentless path coordinate descriptors for recursive tree traversal."""

import sys
from dataclasses import FrozenInstanceError, dataclass, fields
from typing import TYPE_CHECKING, Any, TypeVar, cast

if TYPE_CHECKING:
    from mappingtools.optics.lens import Lens

_T = TypeVar('_T')


def _patch_frozen_slots(cls: type[_T]) -> type[_T]:
    """Rebind frozen-slots `__setattr__`/`__delattr__` closures on Python < 3.13."""
    if sys.version_info < (3, 13):  # pragma: no cover
        field_names = frozenset(f.name for f in fields(cast(Any, cls)))

        def _setattr(self: Any, name: str, value: Any) -> None:
            if type(self) is cls or name in field_names:
                raise FrozenInstanceError(f"cannot assign to field {name!r}")
            super(cls, self).__setattr__(name, value)

        def _delattr(self: Any, name: str) -> None:
            if type(self) is cls or name in field_names:
                raise FrozenInstanceError(f"cannot delete field {name!r}")
            super(cls, self).__delattr__(name)

        type.__setattr__(cls, '__setattr__', _setattr)
        type.__setattr__(cls, '__delattr__', _delattr)
    return cls


def _lineage_key(lineage: tuple[Any, ...]) -> tuple[tuple[Any, bool], ...]:
    return tuple((seg, isinstance(seg, bool)) for seg in lineage)


@dataclass(frozen=True, slots=True, eq=False)
class PathContext:
    """Immutable logical/output coordinate from the root to the current node."""

    lineage: tuple[Any, ...] = ()
    """Sequence of dict keys and list indices from the root to the current node."""

    def __post_init__(self) -> None:
        """Ensure `lineage` is strictly an immutable `tuple`."""
        if not isinstance(self.lineage, tuple):
            raise TypeError(f"PathContext.lineage must be a tuple, got {type(self.lineage).__name__}")

    def __eq__(self, other: object) -> bool:
        """Compare lineages while keeping `bool` and `int` segments distinct."""
        if type(other) is not PathContext:
            return NotImplemented
        return _lineage_key(self.lineage) == _lineage_key(other.lineage)

    def __hash__(self) -> int:
        """Hash lineage while keeping `bool` and `int` segments distinct."""
        return hash(_lineage_key(self.lineage))

    @property
    def depth(self) -> int:
        """Nesting depth of the current node (0 at the root)."""
        return len(self.lineage)

    @property
    def key(self) -> Any | None:
        """Current node's key or list index within its parent container, or `None` at the root.

        Because a literal `None` dict key also yields `ctx.key is None` (with
        `lineage == (None,)`), check `ctx.depth > 0` to distinguish the root
        from a node stored under key `None`.
        """
        return self.lineage[-1] if self.lineage else None

    def child(self, segment: Any) -> 'PathContext':
        """Return a new PathContext extended by one key or list index."""
        return PathContext((*self.lineage, segment))

    @property
    def lens(self) -> 'Lens[Any, Any]':
        """Lazily build a Lens focusing from the root to this subscriptable lineage."""
        from mappingtools.optics.lens import Lens

        if not self.lineage:
            return Lens(lambda s: s, lambda _s, v: v)
        return Lens.path(*self.lineage)


_patch_frozen_slots(PathContext)
