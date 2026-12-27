"""Conflict-resolution strategies and decision-tree metric evaluators for `combine()`."""

import math
import operator
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol, cast

from mappingtools._compat import _patch_frozen_slots
from mappingtools.equivalence import (
    Equivalence,
    _AtomUnionBase,
    _format_atom,
    _UnsupportedTypeError,
)
from mappingtools.typing import MISSING, Combine, T, Tree

__all__ = [
    'AtomUnion',
    'BoundDecisionMetric',
    'DecisionMetric',
    'DecisionMetricOperator',
    'LogicalResolver',
    'NumericResolver',
    'Resolver',
    'ResolverType',
    'UnionCombine',
]

try:
    from enum import member
except ImportError:  # pragma: no cover
    class member:  # noqa: N801 this is for python <3.11
        """
        Forces item to become an Enum member during class creation.
        """

        def __init__(self, value):
            self.value = value

        def __call__(self, *args, **kwargs):
            return self.value(*args, **kwargs)


# region Resolvers

def _validate_eq(eq: Any) -> Equivalence:
    if not isinstance(eq, Equivalence):
        raise TypeError(f"Expected Equivalence instance, got {type(eq).__name__}")
    return eq


def _validate_keep(keep: Any) -> Literal['first', 'last']:
    if keep not in ('first', 'last'):
        raise ValueError(f"keep must be 'first' or 'last', got {_format_atom(keep)}")
    return keep


def _is_same_value(first: Any, second: Any) -> bool:
    """Compare two values with exact type matching (prevents True == 1 and int/float conflation)."""
    return type(first) is type(second) and first == second


_EXACT_IMMUTABLE_SCALARS: Final[frozenset[type]] = frozenset((bool, int, float, str, bytes))


def _is_exact_scalar_equal(first: Any, second: Any) -> bool:
    """Compare two exact built-in immutable scalars without invoking custom `__eq__`."""
    if first is None or second is None:
        return first is None and second is None
    if first is MISSING or second is MISSING:
        return first is MISSING and second is MISSING
    tf = type(first)
    if tf not in _EXACT_IMMUTABLE_SCALARS or tf is not type(second):
        return False
    if tf is bool:
        return first is second
    if tf is float and math.isnan(first) and math.isnan(second):
        return True
    return bool(first == second)


def _all_resolver(first: Any, last: Any) -> Any:
    """Keep both values as a tuple in a conflict.
    If either value is already a tuple, we will not nest it further but just combine them into a single flat tuple."""
    first_tuple = first if isinstance(first, tuple) else (first,)
    last_tuple = last if isinstance(last, tuple) else (last,)
    return first_tuple + last_tuple


def _coalesce_first_resolver(first: Any, last: Any) -> Any:
    """Return the first if it is not None otherwise return the last value."""
    return last if first is None else first


def _coalesce_last_resolver(first: Any, last: Any) -> Any:
    """Return the last if it is not None otherwise return the first value."""
    return first if last is None else last


def _fail_resolver(first: Any, last: Any) -> Any:
    """Raise a ValueError on any conflict."""
    raise ValueError(f"Trees must be structurally mutually exclusive. Conflict at leaf. Old: {first}, New: {last}")


def _first_resolver(first: Any, _: Any) -> Any:
    return first


def _last_resolver(_: Any, last: Any) -> Any:
    return last


def _mark_resolver(first: Any, last: Any) -> dict[str, Any]:
    """Defer the conflict by returning a marked dictionary containing both values."""
    return {"__conflict__": (first, last)}


def _null_resolver(_: Any, __: Any) -> Any:
    """Always return None on a conflict."""
    return None


def _prefer_first_resolver(first: Any, last: Any) -> Any:
    """Return the first if it is a truthy value, otherwise return the last value."""

    if isinstance(first, bool) and isinstance(last, bool):
        # Special case for booleans: prefer True over False
        return first

    return first or last


def _prefer_last_resolver(first: Any, last: Any) -> Any:
    """Return the last if it is a truthy value, otherwise return the first value."""

    if isinstance(first, bool) and isinstance(last, bool):
        # Special case for booleans: prefer True over False
        return last

    return last or first


def _strict_resolver(first: Any, last: Any) -> Any:
    """Return the value if both are identical, otherwise raise a ValueError."""
    if _is_same_value(first, last):
        return first
    raise ValueError(f"Strict conflict detected at leaf. Old: {first}, New: {last}")


def _type_safe_resolver(first: Any, last: Any) -> Any:
    """Return the new value if it shares the exact same type as the old value, otherwise raise a TypeError."""
    if type(first) is type(last):
        return last
    raise TypeError(f"Type strictness violated at leaf. Expected {type(first).__name__}, got {type(last).__name__}")


def _union_resolver(first: Any, last: Any) -> frozenset[Any]:
    """Combine both values into a frozenset.
    If either value is already a frozenset, unpack it into the new set."""
    first_set = first if isinstance(first, frozenset) else frozenset([first])
    last_set = last if isinstance(last, frozenset) else frozenset([last])
    return first_set | last_set


def _void_resolver(_: Any, __: Any) -> Any:
    """Always return MISSING on a conflict, which will cause the key to be removed from the result."""
    return MISSING


def _reconstruct_atom_union(items: tuple[Any, ...], eq: Equivalence) -> 'AtomUnion':
    return AtomUnion(items, eq=eq)


class AtomUnion(_AtomUnionBase):
    """Frozen, slotted union of distinct equivalence classes (not a `tuple`).

    Stores live references to representative atoms inside a read-only mapping
    proxy (shallow immutability: mutating a contained mutable atom retroactively
    breaks uniqueness invariants). Instances are unhashable (`__hash__ = None`)
    and expose the governing `Equivalence` via the read-only `.eq` property.

    - **Membership (`in`):** equivalence-aware under the union's `Equivalence`
      in $O(1)$ time; returns `False` for unsupported value types while still
      propagating genuine `TypeError` bugs from a user `normalizer`.
    - **Equality (`==`):** order-insensitive strict multiset comparison of the
      stored representative atoms via `Equivalence.STRICT` (ignoring the union's
      own `Equivalence` unless an atom requires its `normalizer` or
      `ignore_keys` context), returning `NotImplemented` for non-`AtomUnion`.
    - **Tree traversal:** kept atomic by `operators.combine()` (and `Resolver.ALL`),
      while `Collection` iteration allows JSON-export transformers such as
      `simplify()` and `strictify()` to expand elements into lists.
    """

    __slots__ = ('_entries', '_eq')
    __hash__ = None  # type: ignore[assignment]

    def __init__(self, items: Iterable[Any] = (), *, eq: Equivalence | None = None) -> None:
        """Initialize an `AtomUnion`, keeping the first representative per equivalence class.

        Args:
            items: Iterable of atoms to store as distinct equivalence classes.
            eq: Optional `Equivalence` specification (defaults to `Equivalence.STRICT`).

        Raises:
            TypeError: If `eq` is not an `Equivalence` or an item has an unsupported type.
            ValueError: If an item contains a circular reference or duplicate normalized key.
        """
        resolved_eq = Equivalence.STRICT if eq is None else _validate_eq(eq)
        entries: dict[tuple[Any, ...], Any] = {}
        for item in items:
            key = resolved_eq.canonicalize(item)
            if key not in entries:
                entries[key] = item
        object.__setattr__(self, '_entries', MappingProxyType(entries))
        object.__setattr__(self, '_eq', resolved_eq)

    @classmethod
    def _from_entries(cls, entries: dict[tuple[Any, ...], Any], eq: Equivalence) -> 'AtomUnion':
        instance = cls.__new__(cls)
        object.__setattr__(instance, '_entries', MappingProxyType(entries))
        object.__setattr__(instance, '_eq', eq)
        return instance

    @property
    def eq(self) -> Equivalence:
        """Return the `Equivalence` specification governing membership and deduplication."""
        return self._eq

    def __setattr__(self, name: str, value: Any) -> None:
        """Reject attribute mutation on immutable `AtomUnion` instances."""
        raise AttributeError(f"cannot modify attribute {name!r} of immutable AtomUnion")

    def __delattr__(self, name: str) -> None:
        """Reject attribute deletion on immutable `AtomUnion` instances."""
        raise AttributeError(f"cannot delete attribute {name!r} of immutable AtomUnion")

    def __reduce__(
        self,
    ) -> tuple[Callable[[tuple[Any, ...], Equivalence], 'AtomUnion'], tuple[tuple[Any, ...], Equivalence]]:
        """Support pickling by reconstructing from representative atoms and `Equivalence`."""
        return (_reconstruct_atom_union, (tuple(self._entries.values()), self._eq))

    def __iter__(self) -> Iterator[Any]:
        """Yield representative atoms in insertion order."""
        return iter(self._entries.values())

    def __len__(self) -> int:
        """Return the number of distinct equivalence classes."""
        return len(self._entries)

    def __contains__(self, item: object) -> bool:
        """Check membership in $O(1)$ using the union's `Equivalence` relation."""
        try:
            key = self._eq.canonicalize(item)
        except _UnsupportedTypeError:
            return False
        return key in self._entries

    def __eq__(self, other: object) -> bool:
        """Compare two `AtomUnion` instances by order-insensitive strict multiset equality."""
        if self is other:
            return True
        if type(other) is not AtomUnion:
            return NotImplemented
        if len(self._entries) != len(other._entries):
            return False
        strict = Equivalence.STRICT
        if self._eq == strict and other._eq == strict:
            return self._entries.keys() == other._entries.keys()
        if (
            self._eq.normalizer is None
            and not self._eq._canonical_ignore_keys
            and other._eq.normalizer is None
            and not other._eq._canonical_ignore_keys
        ):
            return Counter(strict.canonicalize(v) for v in self._entries.values()) == Counter(
                strict.canonicalize(v) for v in other._entries.values()
            )
        return Counter(self._eq._strict_canonicalize(v) for v in self._entries.values()) == Counter(
            other._eq._strict_canonicalize(v) for v in other._entries.values()
        )

    def __repr__(self) -> str:
        """Return a bounded representation of the representative atoms."""
        return _format_atom(self)


class UnionCombine(Protocol):
    """Callable matching `Combine` with named `first`/`last` parameters and `AtomUnion` return."""

    def __call__(self, first: Any, last: Any) -> AtomUnion:
        """Combine two atoms into an `AtomUnion`."""
        ...


def _strict_with_eq(eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Combine[Any]:
    _validate_eq(eq)
    _validate_keep(keep)

    def resolve(first: Any, last: Any) -> Any:
        if eq.equal(first, last):
            return first if keep == 'first' else last
        raise ValueError(f"Strict conflict detected at atom. Old: {_format_atom(first)}, New: {_format_atom(last)}")

    return resolve


def _union_with_eq(
    eq: Equivalence,
    *,
    keep: Literal['first', 'last'] = 'first',
) -> UnionCombine:
    _validate_eq(eq)
    _validate_keep(keep)

    def resolve(first: Any, last: Any) -> AtomUnion:
        if isinstance(first, AtomUnion) and (first._eq is eq or first._eq == eq):
            merged = first._entries.copy()
        elif isinstance(first, AtomUnion):
            merged = {}
            for v in first:
                key = eq.canonicalize(v)
                if key not in merged or keep == 'last':
                    merged[key] = v
        else:
            merged = {eq.canonicalize(first): first}

        if isinstance(last, AtomUnion) and (last._eq is eq or last._eq == eq):
            last_items: Iterable[tuple[tuple[Any, ...], Any]] = last._entries.items()
        elif isinstance(last, AtomUnion):
            last_items = ((eq.canonicalize(v), v) for v in last)
        else:
            last_items = ((eq.canonicalize(last), last),)

        for key, item in last_items:
            if key not in merged or keep == 'last':
                merged[key] = item
        return AtomUnion._from_entries(merged, eq)

    return resolve


class DecisionMetricOperator(Protocol):
    """Protocol for decision-metric callables invoked at each `combine()` resolution boundary."""

    def __call__(self, t1: Any, t2: Any, resolved: Any) -> Any:
        """Compute a metric value from the two input atoms (`t1`, `t2`) and their `resolved` outcome."""
        ...


def _make_provenance_eq_op(eq: Equivalence) -> DecisionMetricOperator:
    def op(t1: Any, t2: Any, resolved: Any) -> int | None:
        if t1 is MISSING:
            return 1
        if t2 is MISSING:
            return 0
        if isinstance(resolved, (dict, list)):
            if resolved is t1:
                return 0
            if resolved is t2:
                return 1
            if eq.equal(resolved, t1):
                return 0
            if eq.equal(resolved, t2):
                return 1
            return None
        if eq.equal(resolved, t1):
            if _is_exact_scalar_equal(t1, t2):
                return 0
            if type(resolved) in _EXACT_IMMUTABLE_SCALARS or resolved is None or resolved is MISSING:
                if _is_exact_scalar_equal(resolved, t1):
                    return 0
                if _is_exact_scalar_equal(resolved, t2):
                    return 1
                return 0
            if isinstance(resolved, (tuple, frozenset)):
                return 0
            if resolved is t1:
                return 0
            if resolved is t2:
                return 1
            return 0
        if resolved is t2 or eq.equal(resolved, t2):
            return 1
        return None

    return op


def _make_eq_metric_op(metric_name: str, eq: Equivalence) -> DecisionMetricOperator:
    if metric_name == 'AUDIT':
        def op(t1: Any, t2: Any, resolved: Any) -> str:
            if t1 is MISSING or t2 is MISSING or eq.equal(t1, t2):
                return 'clean'
            return f"conflict: `{_format_atom(t1)}` vs `{_format_atom(t2)}` -> `{_format_atom(resolved)}`"
        return op
    if metric_name == 'CHANGELOG':
        def op(t1: Any, t2: Any, resolved: Any) -> str:
            if t1 is MISSING:
                return 'added'
            if t2 is MISSING or eq.equal(resolved, t1):
                return 'unchanged'
            return 'updated'
        return op
    if metric_name == 'CHANGE_COUNT':
        def op(t1: Any, t2: Any, resolved: Any) -> int:
            if t1 is MISSING:
                return 1
            if t2 is MISSING:
                return 0
            return 0 if eq.equal(resolved, t1) else 1
        return op
    if metric_name == 'CONFLICT_COUNT':
        def op(t1: Any, t2: Any, resolved: Any) -> int:
            if t1 is MISSING or t2 is MISSING:
                return 0
            return 0 if eq.equal(t1, t2) else 1
        return op
    if metric_name == 'PROVENANCE':
        return _make_provenance_eq_op(eq)
    raise ValueError(f"Unsupported DecisionMetric: {metric_name}")


@dataclass(frozen=True, slots=True)
class BoundDecisionMetric:
    """`DecisionMetric` bound to an `Equivalence` relation, preserving name, equality, pickling, and `.of()`.

    Supports value equality and hashing based on `(metric, eq, name)`.
    """

    metric: 'DecisionMetric'
    """Underlying `DecisionMetric` enum member."""

    eq: Equivalence
    """`Equivalence` specification evaluated at resolution boundaries."""

    name: str
    """Metric key name exposed via `.__name__` for `operators.combine()`."""

    operator: DecisionMetricOperator = field(init=False, repr=False, compare=False)
    """Compiled equivalence-aware metric callable invoked by `__call__()` and `.of()`."""

    def __post_init__(self) -> None:
        """Validate constructor arguments and compile the bound metric operator."""
        if not isinstance(self.metric, DecisionMetric):
            raise TypeError(f"metric must be DecisionMetric, got {type(self.metric).__name__}")
        _validate_eq(self.eq)
        if not isinstance(self.name, str):
            raise TypeError(f"name must be str, got {type(self.name).__name__}")
        if not self.name:
            raise ValueError('name must be a non-empty str.')
        object.__setattr__(self, 'operator', _make_eq_metric_op(self.metric.name, self.eq))

    def __repr__(self) -> str:
        """Return a readable representation without leaking internal closure addresses."""
        if self.name == self.metric.name:
            return f"BoundDecisionMetric({self.metric.name}, eq={self.eq!r})"
        return f"BoundDecisionMetric({self.metric.name}, eq={self.eq!r}, name={self.name!r})"

    def __reduce__(self) -> tuple[type['BoundDecisionMetric'], tuple['DecisionMetric', Equivalence, str]]:
        """Support pickling by reconstructing from `(metric, eq, name)`."""
        return (BoundDecisionMetric, (self.metric, self.eq, self.name))

    @property
    def __name__(self) -> str:
        """Expose metric name for `operators.combine()` keying."""
        return self.name

    def __call__(self, t1: Any, t2: Any, resolved: Any) -> Any:
        """Evaluate the bound decision metric at a resolution boundary."""
        return self.operator(t1, t2, resolved)

    def of(self, combined_tree: Tree[T], side: int) -> Tree[Any]:
        """Apply this bound metric unilaterally over a tree from `side` (0 or 1)."""
        return DecisionMetric.calculate(combined_tree, side, self.operator)


_patch_frozen_slots(BoundDecisionMetric)


class Resolver(Enum):
    """Defines strategies for resolving conflicts between scalar or stopped composite atoms during `combine()`."""

    ALL = member(_all_resolver)
    """Combine both values into a flat tuple."""

    COALESCE_FIRST = member(_coalesce_first_resolver)
    """Return the first value if it is not None, otherwise return the last value."""

    COALESCE_LAST = member(_coalesce_last_resolver)
    """Return the last value if it is not None, otherwise return the first value."""

    FAIL = member(_fail_resolver)
    """Raise a ValueError blindly on any intersection, enforcing that the trees are structurally mutually exclusive."""

    FIRST = member(_first_resolver)
    """Keep the original value in a conflict."""

    LAST = member(_last_resolver)
    """Overwrite the original value with the new one."""

    MARK = member(_mark_resolver)
    """Defer the conflict by returning a dictionary tagged with '__conflict__'."""

    NULL = member(_null_resolver)
    """Always return None on a conflict."""

    PREFER_FIRST = member(_prefer_first_resolver)
    """Return the first if it is a truthy value, otherwise return the last value."""

    PREFER_LAST = member(_prefer_last_resolver)
    """Return the last if it is a truthy value, otherwise return the first value."""

    STRICT = member(_strict_resolver)
    """Return the value if both are identical, otherwise raise a ValueError."""

    TYPE_SAFE = member(_type_safe_resolver)
    """Accept the new value only if it shares the exact same type as the original value, otherwise raise a TypeError."""

    UNION = member(_union_resolver)
    """Combine both values into a flat frozenset."""

    VOID = member(_void_resolver)
    """Always return MISSING on a conflict, which will cause the key to be removed from the result."""

    @classmethod
    def strict(cls, eq: Equivalence, *, keep: Literal['first', 'last'] = 'first') -> Combine[Any]:
        """Return a resolver accepting conflicts equivalent under `eq`, else raising `ValueError`.

        Returns a live reference to the winning operand (`first` or `last`).

        Args:
            eq: `Equivalence` specification used to compare conflicting atoms.
            keep: Which representative to return when equivalent (`'first'` or `'last'`).

        Returns:
            A binary conflict resolver callable.

        Raises:
            TypeError: If `eq` is not an `Equivalence` instance.
            ValueError: If `keep` is not `'first'` or `'last'`.
        """
        return _strict_with_eq(eq, keep=keep)

    @classmethod
    def union(
        cls,
        eq: Equivalence,
        *,
        keep: Literal['first', 'last'] = 'first',
    ) -> UnionCombine:
        """Return a resolver collecting distinct whole conflicting atoms into an `AtomUnion`.

        Existing `AtomUnion` operands are unpacked/flattened across `reduce()` folds
        (reusing internal entries in $O(1)$ per class when the operand uses an equal `Equivalence`).
        When two operands belong to the same equivalence class, `keep='first'`
        preserves the earlier representative while `keep='last'` replaces it.

        Args:
            eq: `Equivalence` specification defining equivalence classes.
            keep: Representative selection policy (`'first'` or `'last'`).

        Returns:
            A binary conflict resolver returning an `AtomUnion`.

        Raises:
            TypeError: If `eq` is not an `Equivalence` instance.
            ValueError: If `keep` is not `'first'` or `'last'`.
        """
        return _union_with_eq(eq, keep=keep)


class LogicalResolver(Enum):
    AND = member(operator.and_)
    """Take the logical AND of the old and new values (supports booleans, bitmasks, and sets)."""

    OR = member(operator.or_)
    """Take the logical OR of the old and new values (supports booleans, bitmasks, and sets)."""

    XOR = member(operator.xor)
    """Take the logical XOR of the old and new values (supports booleans, bitmasks, and sets)."""


def _ema_resolver(first: Any, last: Any) -> Any:
    """Calculate the exponential moving average (alpha=0.5) of the old and new values."""
    return (first + last) * 0.5


class NumericResolver(Enum):
    MAX = member(max)
    """Take the maximum of the old and new values."""

    MIN = member(min)
    """Take the minimum of the old and new values."""

    MUL = member(operator.mul)
    """Multiply the old and new values in a conflict."""

    SUM = member(operator.add)
    """Sum the old and new values in a conflict."""

    EMA = member(_ema_resolver)
    """Calculate the exponential moving average (alpha=0.5) of the old and new values."""


ResolverType = Resolver | LogicalResolver | NumericResolver


# endregion Resolvers

# region Decision Metrics

def _audit_metric(t1: Any, t2: Any, resolved: Any) -> str:
    if t1 is MISSING or t2 is MISSING:
        return "clean"
    if _is_same_value(t1, t2):
        return "clean"
    return f"conflict: `{t1}` vs `{t2}` -> `{resolved}`"


def _change_metric(t1: Any, t2: Any, resolved: Any) -> str:
    """Determine the change status of the resolved value."""
    if t1 is MISSING:
        return "added"
    if t2 is MISSING:
        return "unchanged"
    if _is_same_value(resolved, t1):
        return "unchanged"
    return "updated"


def _conflict_count_metric(t1: Any, t2: Any, resolved: Any) -> int:
    """Count the number of conflicts at decision boundaries in the tree."""
    if t1 is MISSING or t2 is MISSING:
        return 0
    return 0 if _is_same_value(t1, t2) else 1


def _change_count_metric(t1: Any, t2: Any, resolved: Any) -> int:
    """Count the number of changes at decision boundaries in the tree."""
    if t1 is MISSING:
        return 1
    if t2 is MISSING:
        return 0
    return 0 if _is_same_value(resolved, t1) else 1


def _provenance_metric(t1: Any, t2: Any, resolved: Any) -> int | None:
    """Determine the provenance of the resolved value based on its origin."""
    if t1 is MISSING:
        return 1
    if t2 is MISSING:
        return 0
    if isinstance(resolved, (dict, list)):
        if resolved is t1:
            return 0
        if resolved is t2:
            return 1
    if _is_same_value(resolved, t1):
        return 0
    if _is_same_value(resolved, t2):
        return 1
    return None


class DecisionMetric(Enum):
    """
    Decision metrics are used to evaluate the outcome of a merge operation,
    providing insights into the nature of the resolution.
    """

    AUDIT = member(_audit_metric)
    """Produces 'clean' or a conflict description string at decision boundaries."""

    CHANGELOG = member(_change_metric)
    """Produces 'added', 'updated', or 'unchanged' relative to tree1."""

    CHANGE_COUNT = member(_change_count_metric)
    """Counts the number of changes at decision boundaries in the tree."""

    CONFLICT_COUNT = member(_conflict_count_metric)
    """Counts the number of conflicts at decision boundaries in the tree."""

    PROVENANCE = member(_provenance_metric)
    """Produces 0 (tree1 wins), 1 (tree2 wins), or None (aggregative/composite) at decision boundaries."""

    @classmethod
    def _calculate(cls, x: Any, side: int, decision_operator: DecisionMetricOperator | None) -> Any:
        if isinstance(x, dict):
            return {k: (MISSING if v is MISSING else cls._calculate(v, side, decision_operator)) for k, v in
                    x.items()}
        elif isinstance(x, list):
            return [(MISSING if v is MISSING else cls._calculate(v, side, decision_operator)) for v in x]
        else:
            if callable(decision_operator):
                return decision_operator(x, MISSING, x) if side == 0 else decision_operator(MISSING, x, x)
            return None

    @classmethod
    def calculate(
            cls,
            combined_tree: Tree[Any],
            side: int,
            decision_op: DecisionMetricOperator | None = None
    ) -> Tree[Any]:
        return cls._calculate(combined_tree, side=side, decision_operator=decision_op)

    def of(self, combined_tree: Tree[T], side: int) -> Tree[Any]:
        """Apply this metric unilaterally over a tree from `side` (0 or 1)."""
        decision_op: DecisionMetricOperator = cast(DecisionMetricOperator, self.value)
        return self.calculate(combined_tree, side, decision_op)

    def with_equivalence(self, eq: Equivalence, *, name: str | None = None) -> BoundDecisionMetric:
        """Bind this metric to an `Equivalence` specification.

        Bound metrics preserve baseline semantics with `eq.equal()` replacing Python `==`:

        - `AUDIT`: formats conflicts with bounded `reprlib` formatting.
        - `CHANGELOG` / `CHANGE_COUNT`: return `'unchanged'` / `0` when `t2 is MISSING`.
        - `CONFLICT_COUNT`: returns `0` when either side is `MISSING` or `eq.equal(t1, t2)`.
        - `PROVENANCE`: uses identity-first tie-breaking (`is`) only for containers or
          non-identical scalar pairs (avoiding CPython scalar-interning bias).

        Args:
            eq: `Equivalence` specification used at conflict and change boundaries.
            name: Optional metric key name (defaults to this enum member's name).

        Returns:
            A frozen `BoundDecisionMetric` callable preserving `.name`, equality, pickling, and `.of()`.

        Raises:
            TypeError: If `eq` is not an `Equivalence` or `name` is neither `str` nor `None`.
            ValueError: If `name` is an empty string.
        """
        _validate_eq(eq)
        if name is not None and not isinstance(name, str):
            raise TypeError(f"name must be str or None, got {type(name).__name__}")
        resolved_name = self.name if name is None else name
        if not resolved_name:
            raise ValueError('name must be a non-empty str.')
        return BoundDecisionMetric(self, eq, resolved_name)

    @classmethod
    def nullify(cls, combined_tree: Tree[T]) -> Tree[Any]:
        return cls.calculate(combined_tree, side=0)

# endregion Decision Metrics
