"""Composable binary stopping predicates and presets for controlled tree descent."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, ClassVar, Final, Protocol, TypeVar, cast

from mappingtools._compat import _patch_frozen_slots
from mappingtools.traversal.context import PathContext
from mappingtools.traversal.modes import _require_class_type
from mappingtools.typing import MISSING, CombineContainer

_CONTAINER_TYPES: Final[tuple[type, type]] = (dict, list)
_RuleT = TypeVar('_RuleT', bound='StopRule')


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


def _segments_key(segments: tuple[Any, ...]) -> tuple[tuple[Any, bool], ...]:
    return tuple((seg, isinstance(seg, bool)) for seg in segments)


def _require_hashable(value: Any, *, caller: str) -> Any:
    try:
        hash(value)
    except TypeError as exc:
        raise TypeError(f"{caller} requires hashable keys; got {type(value).__name__}") from exc
    return value


def _sorted_reprs(items: Iterable[Any]) -> str:
    return ', '.join(repr(k) for k in sorted(items, key=lambda x: (type(x).__qualname__, repr(x))))


class StopPredicate(Protocol):
    """Protocol for boundary predicates invoked only on matching `(dict, dict)` or `(list, list)` pairs."""

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        """Return True to halt recursive descent and resolve `(t1, t2)` as an atom."""
        ...


def _wrap_predicate(predicate: Any, needs_context: bool | None = None) -> 'StopRule':
    if isinstance(predicate, StopRule):
        if needs_context is None or predicate.needs_context is needs_context:
            return predicate
        if not isinstance(needs_context, bool):
            raise TypeError(f"needs_context must be bool, got {type(needs_context).__name__}")
        return _PredicateRule(predicate, _needs_context=needs_context)
    if not callable(predicate):
        raise TypeError(f"StopRule predicate must be callable, got {type(predicate).__name__}")
    resolved_nc = bool(getattr(predicate, 'needs_context', True)) if needs_context is None else needs_context
    if not isinstance(resolved_nc, bool):
        raise TypeError(f"needs_context must be bool, got {type(resolved_nc).__name__}")
    return _PredicateRule(predicate, _needs_context=resolved_nc)


class _StopRuleMeta(type):
    def __new__(
        mcls,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        /,
        **kwargs: Any,
    ) -> Any:
        cls = super().__new__(mcls, name, bases, namespace, **kwargs)
        params = namespace.get('__dataclass_params__')
        if params is not None and params.frozen and '__slots__' in namespace:
            _patch_frozen_slots(cls)
        return cls

    def __call__(cls: type[_RuleT], *args: Any, **kwargs: Any) -> _RuleT:
        if cls is StopRule:
            return cast(_RuleT, _wrap_predicate(*args, **kwargs))
        return super().__call__(*args, **kwargs)


class StopRule(metaclass=_StopRuleMeta):
    """Frozen, composable boolean predicate implementing `StopPredicate`.

    Calling `StopRule(predicate, needs_context=None)` wraps any plain callable
    `(t1, t2, ctx) -> bool` (or returns an existing `StopRule` unchanged when
    `needs_context` matches or is omitted).
    """

    __slots__ = ()

    DEEP: ClassVar['StopRule']
    """Identity preset that never stops recursive descent."""

    MAPPINGS_ONLY: ClassVar['StopRule']
    """Preset descending into `dict`s while treating `list`s as atomic (`StopRule.of_type(list)`)."""

    SHALLOW: ClassVar['StopRule']
    """Preset merging root keys only and treating all child collections as atomic (`StopRule.from_depth(1)`)."""

    EMPTY: ClassVar['StopRule']
    """Preset halting descent when either matching `dict` or `list` is empty."""

    @property
    def needs_context(self) -> bool:
        """Whether this rule inspects `PathContext` (subclasses return `False` to skip allocations)."""
        return True

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        """Evaluate whether recursive descent should stop for the given matching container pair."""
        raise NotImplementedError

    def _coerce(self, other: Any) -> 'StopRule | None':
        if isinstance(other, StopRule):
            return other
        if callable(other):
            return _wrap_predicate(other)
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
        """Stop when either container matches any of the specified runtime-checkable types.

        Args:
            *types: One or more runtime-checkable class/type objects.

        Returns:
            A rule that stops when either side is an instance of any given type.
        """
        if not types:
            raise ValueError('StopRule.of_type() requires at least one type.')
        validated = tuple(
            _require_class_type(t, caller='StopRule.of_type()', hint="Pass the object's type instead.")
            for t in types
        )
        try:
            isinstance(None, validated)
        except TypeError as exc:
            raise TypeError(f"StopRule.of_type() requires runtime-checkable types; {exc}") from exc
        return _OfType(validated)

    @staticmethod
    def at(*segments: Any) -> 'PathRule':
        """Stop at the exact lineage matching `segments` (supports `ANY` and `/` chaining).

        Passing zero segments matches the root container pair only (`lineage == ()`).

        Args:
            *segments: Hashable keys, indices, or `ANY` wildcards forming an exact path.

        Returns:
            A composable `PathRule` matching only the exact lineage.
        """
        return PathRule(segments, include_descendants=False)

    @staticmethod
    def under(*segments: Any) -> 'PathRule':
        """Stop at `segments` and any descendant lineage sharing that prefix.

        Because `combine()` stops descending at the first matching ancestor, standalone
        `StopRule.under(...)` behaves identically to `StopRule.at(...)`; combine it with
        `&` (for example, `StopRule.under('meta') & StopRule.of_type(list)`) to scope a
        rule to a subtree. Passing zero segments matches every container including root.

        Args:
            *segments: Hashable keys, indices, or `ANY` wildcards forming a path prefix.

        Returns:
            A composable `PathRule` matching the prefix and all descendants.
        """
        return PathRule(segments, include_descendants=True)

    @staticmethod
    def at_key(*keys: Any) -> 'StopRule':
        """Stop when the current node's key or list index matches any of `keys`.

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
        """Stop when `ctx.depth >= depth` (`0` stops at the root, `1` is shallow).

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
        """Stop when either dict contains all specified `keys` (returns `False` for lists and non-dicts).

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

        Returns `False` for lists and non-dicts.

        Args:
            key: Hashable discriminator key to compare between matching dicts.

        Returns:
            A relational rule matching mismatched variants.
        """
        return _DiffKey(_require_hashable(key, caller='StopRule.diff_key()'))


@dataclass(frozen=True, slots=True)
class _PredicateRule(StopRule):
    predicate: StopPredicate
    _needs_context: bool = True

    def __post_init__(self) -> None:
        if not callable(self.predicate):
            raise TypeError(f"StopRule predicate must be callable, got {type(self.predicate).__name__}")
        if not isinstance(self._needs_context, bool):
            raise TypeError(f"needs_context must be bool, got {type(self._needs_context).__name__}")

    @property
    def needs_context(self) -> bool:
        return self._needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        return bool(self.predicate(t1, t2, ctx))

    def __repr__(self) -> str:
        name = getattr(self.predicate, '__name__', repr(self.predicate))
        if self._needs_context:
            return f"StopRule({name})"
        return f"StopRule({name}, needs_context=False)"


@dataclass(frozen=True, slots=True)
class _AnyOf(StopRule):
    rules: tuple[StopRule, ...]
    _needs_context: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, '_needs_context', any(r.needs_context for r in self.rules))

    @property
    def needs_context(self) -> bool:
        return self._needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        for rule in self.rules:  # noqa: SIM110
            if rule(t1, t2, ctx):
                return True
        return False

    def __repr__(self) -> str:
        return '(' + ' | '.join(repr(r) for r in self.rules) + ')'


@dataclass(frozen=True, slots=True)
class _AllOf(StopRule):
    rules: tuple[StopRule, ...]
    _needs_context: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, '_needs_context', any(r.needs_context for r in self.rules))

    @property
    def needs_context(self) -> bool:
        return self._needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        for rule in self.rules:  # noqa: SIM110
            if not rule(t1, t2, ctx):
                return False
        return True

    def __repr__(self) -> str:
        return '(' + ' & '.join(repr(r) for r in self.rules) + ')'


@dataclass(frozen=True, slots=True)
class _Not(StopRule):
    rule: StopRule
    _needs_context: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, '_needs_context', self.rule.needs_context)

    @property
    def needs_context(self) -> bool:
        return self._needs_context

    def __call__(self, t1: CombineContainer, t2: CombineContainer, ctx: PathContext, /) -> bool:
        return not self.rule(t1, t2, ctx)

    def __repr__(self) -> str:
        return f"~{self.rule!r}"


@dataclass(frozen=True, slots=True)
class _Deep(StopRule):
    @property
    def needs_context(self) -> bool:
        return False

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, _ctx: PathContext, /) -> bool:
        return False

    def __repr__(self) -> str:
        return 'StopRule.DEEP'


@dataclass(frozen=True, slots=True)
class _Empty(StopRule):
    @property
    def needs_context(self) -> bool:
        return False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext, /) -> bool:
        return (isinstance(t1, _CONTAINER_TYPES) and not t1) or (isinstance(t2, _CONTAINER_TYPES) and not t2)

    def __repr__(self) -> str:
        return 'StopRule.EMPTY'


@dataclass(frozen=True, slots=True)
class _OfType(StopRule):
    types: tuple[type, ...]
    _exact_types: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, '_exact_types', all(type(t) is type for t in self.types))

    @property
    def needs_context(self) -> bool:
        return False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext, /) -> bool:
        if isinstance(t1, self.types):
            return True
        if self._exact_types and type(t1) is type(t2):
            return False
        return isinstance(t2, self.types)

    def __repr__(self) -> str:
        if self.types == (list,):
            return 'StopRule.MAPPINGS_ONLY'
        names = ', '.join(t.__name__ for t in self.types)
        return f"StopRule.of_type({names})"


@dataclass(frozen=True, slots=True, eq=False)
class PathRule(StopRule):
    """Composable path-matching `StopRule` returned by `StopRule.at()` and `StopRule.under()`.

    Supports vertical segment chaining with `/` (keys, indices, or `ANY`) and keeps
    `bool` and `int` segments distinct in matching, equality, and hashing.
    """

    segments: tuple[Any, ...]
    include_descendants: bool

    def __post_init__(self) -> None:
        """Validate that `segments` is a tuple of hashable non-`StopRule` items."""
        if not isinstance(self.segments, tuple):
            raise TypeError(f"PathRule.segments must be a tuple, got {type(self.segments).__name__}")
        for seg in self.segments:
            if isinstance(seg, StopRule):
                raise TypeError('Cannot use a StopRule as a path segment; pass a key, index, or ANY.')
            _require_hashable(seg, caller='PathRule')

    def __eq__(self, other: object) -> bool:
        """Compare path rules while keeping `bool` and `int` segments distinct."""
        if type(other) is not PathRule:
            return NotImplemented
        return (
            self.include_descendants is other.include_descendants
            and _segments_key(self.segments) == _segments_key(other.segments)
        )

    def __hash__(self) -> int:
        """Hash path rules while keeping `bool` and `int` segments distinct."""
        return hash((self.include_descendants, _segments_key(self.segments)))

    def __truediv__(self, segment: Any) -> 'PathRule':
        """Extend this path rule by one hashable segment (key, index, or `ANY`)."""
        if isinstance(segment, StopRule):
            raise TypeError('Cannot append a StopRule as a path segment; pass a key, index, or ANY.')
        _require_hashable(segment, caller='PathRule')
        return PathRule((*self.segments, segment), include_descendants=self.include_descendants)

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext, /) -> bool:
        """Return True when `ctx.lineage` matches this path rule."""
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

    def __repr__(self) -> str:
        """Return a readable `StopRule.at(...)` or `StopRule.under(...)` representation."""
        factory = 'under' if self.include_descendants else 'at'
        args = ', '.join(repr(s) for s in self.segments)
        return f"StopRule.{factory}({args})"


@dataclass(frozen=True, slots=True)
class _AtKey(StopRule):
    key_pairs: frozenset[tuple[Any, bool]]

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext, /) -> bool:
        lineage = ctx.lineage
        if not lineage:
            return False
        key = lineage[-1]
        return (key, isinstance(key, bool)) in self.key_pairs

    def __repr__(self) -> str:
        return f"StopRule.at_key({_sorted_reprs(k for k, _ in self.key_pairs)})"


@dataclass(frozen=True, slots=True)
class _FromDepth(StopRule):
    depth: int

    def __call__(self, _t1: CombineContainer, _t2: CombineContainer, ctx: PathContext, /) -> bool:
        return ctx.depth >= self.depth

    def __repr__(self) -> str:
        if self.depth == 1:
            return 'StopRule.SHALLOW'
        return f"StopRule.from_depth({self.depth})"


@dataclass(frozen=True, slots=True)
class _HasKeys(StopRule):
    keys: frozenset[Any]

    @property
    def needs_context(self) -> bool:
        return False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext, /) -> bool:
        return (isinstance(t1, dict) and self.keys <= t1.keys()) or (
            isinstance(t2, dict) and self.keys <= t2.keys()
        )

    def __repr__(self) -> str:
        return f"StopRule.has_keys({_sorted_reprs(self.keys)})"


@dataclass(frozen=True, slots=True)
class _DiffKey(StopRule):
    key: Any

    @property
    def needs_context(self) -> bool:
        return False

    def __call__(self, t1: CombineContainer, t2: CombineContainer, _ctx: PathContext, /) -> bool:
        if not (isinstance(t1, dict) and isinstance(t2, dict)):
            return False
        v1 = t1.get(self.key, MISSING)
        v2 = t2.get(self.key, MISSING)
        if v1 is v2:
            return False
        if v1 is MISSING or v2 is MISSING:
            return True
        return isinstance(v1, bool) != isinstance(v2, bool) or bool(v1 != v2)

    def __repr__(self) -> str:
        return f"StopRule.diff_key({self.key!r})"


StopRule.DEEP = _Deep()
StopRule.MAPPINGS_ONLY = StopRule.of_type(list)
StopRule.SHALLOW = StopRule.from_depth(1)
StopRule.EMPTY = _Empty()
