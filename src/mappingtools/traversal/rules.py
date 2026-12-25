"""Composable binary stopping predicates and presets for controlled tree descent."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any, ClassVar, Protocol

from mappingtools.traversal.context import PathContext
from mappingtools.traversal.modes import _require_class_type
from mappingtools.typing import MISSING, CombineContainer


class _Wildcard(Enum):
    ANY = 'ANY'

    def __repr__(self) -> str:
        return 'ANY'


ANY = _Wildcard.ANY
"""Copy- and pickle-safe single-segment wildcard singleton for path rules."""


def _segment_eq(left: Any, right: Any) -> bool:
    if left is right:
        return True
    if isinstance(left, bool) is not isinstance(right, bool):
        return False
    return bool(left == right)


def _require_hashable(value: Any, *, caller: str) -> Any:
    try:
        hash(value)
    except TypeError as exc:
        raise TypeError(f"{caller} requires hashable keys; got {type(value).__name__}") from exc
    return value


class StopPredicate(Protocol):
    """Protocol for strictly binary boundary predicates controlling recursive descent."""

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        """Return True to halt recursive descent and resolve (t1, t2) as an atom."""
        ...


class StopRule:
    """Frozen, composable boolean predicate implementing StopPredicate."""

    __slots__ = ()
    needs_context: ClassVar[bool] = True

    DEEP: ClassVar['StopRule']
    MAPPINGS_ONLY: ClassVar['StopRule']
    SHALLOW: ClassVar['StopRule']
    EMPTY: ClassVar['StopRule']

    def __new__(cls, *args: Any, **kwargs: Any) -> 'StopRule':
        """Wrap plain callables in _PredicateRule when instantiating StopRule directly."""
        if cls is StopRule:
            return super().__new__(_PredicateRule)
        return super().__new__(cls)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        """Evaluate whether recursive descent should stop for the given container pair."""
        raise NotImplementedError

    def _coerce(self, other: Any) -> 'StopRule | None':
        if isinstance(other, StopRule):
            return other
        if callable(other):
            return _PredicateRule(other)
        return None

    def __or__(self, other: Any) -> 'StopRule':
        """Combine two rules with short-circuiting logical OR into a flat AST node."""
        rule = self._coerce(other)
        if rule is None:
            return NotImplemented
        left = self.rules if isinstance(self, _AnyOf) else (self,)
        right = rule.rules if isinstance(rule, _AnyOf) else (rule,)
        return _AnyOf((*left, *right))

    def __ror__(self, other: Any) -> 'StopRule':
        """Support plain callables on the left-hand side of `|`."""
        rule = self._coerce(other)
        return NotImplemented if rule is None else rule.__or__(self)

    def __and__(self, other: Any) -> 'StopRule':
        """Combine two rules with short-circuiting logical AND into a flat AST node."""
        rule = self._coerce(other)
        if rule is None:
            return NotImplemented
        left = self.rules if isinstance(self, _AllOf) else (self,)
        right = rule.rules if isinstance(rule, _AllOf) else (rule,)
        return _AllOf((*left, *right))

    def __rand__(self, other: Any) -> 'StopRule':
        """Support plain callables on the left-hand side of `&`."""
        rule = self._coerce(other)
        return NotImplemented if rule is None else rule.__and__(self)

    def __invert__(self) -> 'StopRule':
        """Negate a rule, collapsing double negation (`~~r is r`)."""
        if isinstance(self, _Not):
            return self.rule
        return _Not(self)

    @staticmethod
    def of_type(*types: type) -> 'StopRule':
        """Stop when either container matches any of the specified types.

        Args:
            *types: One or more class/type objects.

        Returns:
            A rule that stops when either side is an instance of any given type.
        """
        if not types:
            raise ValueError('StopRule.of_type() requires at least one type.')
        validated = tuple(_require_class_type(t, caller='StopRule.of_type()') for t in types)
        return _OfType(validated)

    @staticmethod
    def at(*segments: Any) -> '_PathRule':
        """Stop at the exact lineage matching `segments` (supports `ANY` and `/` chaining).

        Args:
            *segments: Keys, indices, or `ANY` wildcards forming an exact path.

        Returns:
            A composable path rule matching only the exact lineage.
        """
        return _PathRule(segments, include_descendants=False)

    @staticmethod
    def under(*segments: Any) -> '_PathRule':
        """Stop at `segments` and any descendant lineage sharing that prefix.

        Args:
            *segments: Keys, indices, or `ANY` wildcards forming a path prefix.

        Returns:
            A composable path rule matching the prefix and all descendants.
        """
        return _PathRule(segments, include_descendants=True)

    @staticmethod
    def at_key(*keys: Any) -> 'StopRule':
        """Stop when the immediate parent key or list index matches any of `keys`.

        Uses type-safe `(key, isinstance(key, bool))` lookup and requires `ctx.depth > 0`
        so `at_key(None)` matches literal `None` dict keys without matching the root.

        Args:
            *keys: One or more hashable keys or list indices.

        Returns:
            A rule matching any node whose immediate segment is in `keys`.
        """
        if not keys:
            raise ValueError('StopRule.at_key() requires at least one key.')
        pairs = frozenset((_require_hashable(k, caller='StopRule.at_key()'), isinstance(k, bool)) for k in keys)
        return _AtKey(pairs)

    @staticmethod
    def from_depth(depth: int) -> 'StopRule':
        """Stop when `ctx.depth >= depth` (0 stops at the root, 1 is shallow).

        Args:
            depth: Non-negative integer depth threshold (booleans rejected).

        Returns:
            A rule halting descent at or below `depth`.
        """
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise TypeError(f"StopRule.from_depth() requires an int (not bool), got {type(depth).__name__}")
        if depth < 0:
            raise ValueError(f"StopRule.from_depth() requires a non-negative int, got {depth}")
        return _FromDepth(depth)

    @staticmethod
    def has_keys(*keys: Any) -> 'StopRule':
        """Stop when either dict contains all specified `keys` (scalar-safe).

        Args:
            *keys: One or more hashable keys that identify an atomic mapping shape.

        Returns:
            A rule matching when either dict has all given keys.
        """
        if not keys:
            raise ValueError('StopRule.has_keys() requires at least one key.')
        return _HasKeys(frozenset(_require_hashable(k, caller='StopRule.has_keys()') for k in keys))

    @staticmethod
    def diff_key(key: Any) -> 'StopRule':
        """Stop when a discriminator `key` is present on only one dict or has differing values.

        Args:
            key: Hashable discriminator key to compare between matching dicts.

        Returns:
            A relational rule matching mismatched variants (scalar-safe).
        """
        return _DiffKey(_require_hashable(key, caller='StopRule.diff_key()'))


@dataclass(frozen=True, slots=True)
class _PredicateRule(StopRule):
    predicate: Callable[[CombineContainer, CombineContainer, PathContext], bool]
    needs_context: bool = True

    def __post_init__(self) -> None:
        if not callable(self.predicate):
            raise TypeError(f"StopRule predicate must be callable, got {type(self.predicate).__name__}")

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        return bool(self.predicate(t1, t2, ctx))


@dataclass(frozen=True, slots=True)
class _AnyOf(StopRule):
    rules: tuple[StopRule, ...]

    @property
    def needs_context(self) -> bool:
        return any(r.needs_context for r in self.rules)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        for rule in self.rules:  # noqa: SIM110
            if rule(t1, t2, ctx):
                return True
        return False


@dataclass(frozen=True, slots=True)
class _AllOf(StopRule):
    rules: tuple[StopRule, ...]

    @property
    def needs_context(self) -> bool:
        return any(r.needs_context for r in self.rules)

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        for rule in self.rules:  # noqa: SIM110
            if not rule(t1, t2, ctx):
                return False
        return True


@dataclass(frozen=True, slots=True)
class _Not(StopRule):
    rule: StopRule

    @property
    def needs_context(self) -> bool:
        return self.rule.needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext) -> bool:
        return not self.rule(t1, t2, ctx)


@dataclass(frozen=True, slots=True)
class _Deep(StopRule):
    needs_context: ClassVar[bool] = False

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, _ctx: PathContext) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class _Empty(StopRule):
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        return (isinstance(t1, (dict, list)) and not t1) or (isinstance(t2, (dict, list)) and not t2)


@dataclass(frozen=True, slots=True)
class _OfType(StopRule):
    types: tuple[type, ...]
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        if isinstance(t1, self.types):
            return True
        return type(t1) is not type(t2) and isinstance(t2, self.types)


@dataclass(frozen=True, slots=True)
class _PathRule(StopRule):
    segments: tuple[Any, ...]
    include_descendants: bool
    needs_context: ClassVar[bool] = True

    def __truediv__(self, segment: Any) -> '_PathRule':
        """Extend this path rule by one segment (key, index, or `ANY`)."""
        if isinstance(segment, StopRule):
            raise TypeError('Cannot append a StopRule as a path segment; pass a key, index, or ANY.')
        return _PathRule((*self.segments, segment), include_descendants=self.include_descendants)

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        lineage = ctx.lineage
        if self.include_descendants:
            if len(lineage) < len(self.segments):
                return False
        elif len(lineage) != len(self.segments):
            return False
        for pat, actual in zip(self.segments, lineage, strict=False):
            if pat is not ANY and not _segment_eq(pat, actual):
                return False
        return True


@dataclass(frozen=True, slots=True)
class _AtKey(StopRule):
    key_pairs: frozenset[tuple[Any, bool]]
    needs_context: ClassVar[bool] = True

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        return ctx.depth > 0 and (ctx.key, isinstance(ctx.key, bool)) in self.key_pairs


@dataclass(frozen=True, slots=True)
class _FromDepth(StopRule):
    depth: int
    needs_context: ClassVar[bool] = True

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext) -> bool:
        return ctx.depth >= self.depth


@dataclass(frozen=True, slots=True)
class _HasKeys(StopRule):
    keys: frozenset[Any]
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        return (isinstance(t1, dict) and self.keys <= t1.keys()) or (
            isinstance(t2, dict) and self.keys <= t2.keys()
        )


@dataclass(frozen=True, slots=True)
class _DiffKey(StopRule):
    key: Any
    needs_context: ClassVar[bool] = False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext) -> bool:
        if not (isinstance(t1, dict) and isinstance(t2, dict)):
            return False
        v1 = t1.get(self.key, MISSING)
        v2 = t2.get(self.key, MISSING)
        if v1 is MISSING and v2 is MISSING:
            return False
        if v1 is MISSING or v2 is MISSING:
            return True
        if v1 is v2:
            return False
        return isinstance(v1, bool) != isinstance(v2, bool) or bool(v1 != v2)


StopRule.DEEP = _Deep()
StopRule.MAPPINGS_ONLY = StopRule.of_type(list)
StopRule.SHALLOW = StopRule.from_depth(1)
StopRule.EMPTY = _Empty()
