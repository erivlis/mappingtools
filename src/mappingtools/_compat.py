"""Internal compatibility helpers shared across mappingtools modules."""

import sys
from dataclasses import FrozenInstanceError, fields
from typing import Any, TypeVar, cast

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
