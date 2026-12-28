"""Declarative structural equivalence, canonicalization, and versioned TLV fingerprinting."""

import hashlib
import math
import reprlib
import struct
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from dataclasses import replace as dc_replace
from enum import Enum
from functools import lru_cache
from itertools import islice
from operator import itemgetter
from typing import Any, ClassVar, Final, Protocol, TypeAlias

from mappingtools._compat import _patch_frozen_slots
from mappingtools.typing import MISSING

__all__ = [
    'FORMAT_VERSION',
    'Equivalence',
    'Hasher',
    'HasherFactory',
    'SequenceMode',
]

FORMAT_VERSION: Final[int] = 1
"""Wire-format version for versioned streaming TLV fingerprints.

Digests produced by the default BLAKE2b factory embed `person=b'mt.eq.v1'`.
Any backwards-incompatible change to tag bytes, framing, or canonical encoding
increments this constant so old and new digests never silently collide.
"""

_PACK_U64 = struct.Struct('>Q').pack
_PACK_F64 = struct.Struct('>d').pack
_BLAKE2B_PERSON: Final[bytes] = b'mt.eq.v1'
_STREAM_CHUNK_THRESHOLD: Final[int] = 4096

_EXACT_SCALAR_TYPES: Final[frozenset[type]] = frozenset((bool, int, float, str, bytes, bytearray))
_EXACT_CONTAINER_TYPES: Final[frozenset[type]] = frozenset((dict, list, tuple, set, frozenset))
_EXACT_KNOWN_TYPES: Final[frozenset[type]] = _EXACT_SCALAR_TYPES | _EXACT_CONTAINER_TYPES
_EXACT_IMMUTABLE_SCALAR_TYPES: Final[frozenset[type]] = frozenset((bool, int, float, str, bytes))

_TAG_NONE: Final[bytes] = b'\x00'
_TAG_FALSE: Final[bytes] = b'\x01'
_TAG_TRUE: Final[bytes] = b'\x02'
_TAG_INT: Final[bytes] = b'\x03'
_TAG_FLOAT: Final[bytes] = b'\x04'
_TAG_NAN: Final[bytes] = b'\x05'
_TAG_STR: Final[bytes] = b'\x06'
_TAG_BYTES: Final[bytes] = b'\x07'
_TAG_MISSING: Final[bytes] = b'\x08'
_TAG_SEQ: Final[bytes] = b'\x10'
_TAG_MULTISET: Final[bytes] = b'\x11'
_TAG_SET: Final[bytes] = b'\x12'
_TAG_PY_SET: Final[bytes] = b'\x13'
_TAG_ATOM_UNION: Final[bytes] = b'\x14'
_TAG_NAMED_TUPLE: Final[bytes] = b'\x15'
_TAG_DICT: Final[bytes] = b'\x20'
_TAG_ODICT: Final[bytes] = b'\x21'
_TAG_ENTRY: Final[bytes] = b'\x22'
_TAG_CONTAINER_DIGEST: Final[bytes] = b'\x29'
_TAG_TYPED_CONTAINER: Final[bytes] = b'\x30'

_CANON_NONE: Final[tuple[str]] = ('none',)
_CANON_FALSE: Final[tuple[str, bool]] = ('bool', False)
_CANON_TRUE: Final[tuple[str, bool]] = ('bool', True)
_CANON_NAN: Final[tuple[str]] = ('nan',)
_CANON_MISSING: Final[tuple[str]] = ('missing',)
_CANON_IGNORED_OPAQUE: Final[tuple[str]] = ('ignored_opaque',)
_ABSENT: Final[object] = object()
_UNSET: Final[object] = object()


class _BoundedRepr(reprlib.Repr):
    """Bounded repr formatter covering Mapping, sequence, set, and AtomUnion types."""

    def repr1(self, x: Any, level: int) -> str:
        t = type(x)
        if t not in (dict, list, tuple, set, frozenset, str, bytes, bytearray):
            if isinstance(x, _AtomUnionBase):
                return f"{t.__name__}({self.repr_tuple(tuple(islice(x, self.maxtuple + 1)), level)})"
            if isinstance(x, Mapping):
                return f"{t.__name__}({self.repr_dict(x, level)})"  # type: ignore[arg-type]
            if isinstance(x, tuple):
                return f"{t.__name__}({self.repr_tuple(x, level)})"
            if isinstance(x, list):
                return f"{t.__name__}({self.repr_list(x, level)})"
            if isinstance(x, (set, frozenset)):
                return f"{t.__name__}({self.repr_set(x, level)})"  # type: ignore[arg-type]
        return super().repr1(x, level)


_REPR = _BoundedRepr()


class _UnsupportedTypeError(TypeError):
    """Internal marker subclass distinguishing unsupported value types from normalizer TypeErrors."""


class _AtomUnionBase(Collection[Any]):
    """Internal marker base class shared with resolvers.AtomUnion to avoid circular imports."""

    __slots__ = ()


class SequenceMode(Enum):
    """Defines sequence order and multiplicity semantics."""

    ORDERED = 'ordered'
    """Preserve element order and duplicates."""

    MULTISET = 'multiset'
    """Ignore element order while preserving duplicates."""

    SET = 'set'
    """Ignore element order and duplicates."""


class Hasher(Protocol):
    """Minimal streaming hash object protocol compatible with `hashlib` hashers.

    Custom hashers must produce fixed-width `bytes` digests for every call on a
    given factory, because container and unordered-element digests are framed
    without an explicit digest-length prefix. Only the default BLAKE2b factory
    applies `person=b'mt.eq.v1'` domain separation; custom factories own their
    own format/version namespacing.
    """

    def update(self, data: bytes, /) -> None:
        """Feed bytes into the streaming hash state."""
        ...

    def digest(self) -> bytes:
        """Return the finalized fixed-width binary digest."""
        ...


HasherFactory: TypeAlias = Callable[[], Hasher]
"""Zero-argument factory producing a fresh streaming `Hasher` instance."""


def _is_namedtuple(value: Any) -> bool:
    t = type(value)
    if t is tuple:
        return False
    return issubclass(t, tuple) and isinstance(getattr(t, '_fields', None), tuple)


def _is_container(value: Any) -> bool:
    t = type(value)
    if t in _EXACT_CONTAINER_TYPES:
        return True
    if t in _EXACT_SCALAR_TYPES or value is None or value is MISSING:
        return False
    return isinstance(value, (Mapping, list, tuple, set, frozenset, _AtomUnionBase))


def _is_supported_value(value: Any) -> bool:
    t = type(value)
    if t in _EXACT_KNOWN_TYPES or value is None or value is MISSING:
        return True
    return isinstance(value, (Mapping, list, tuple, set, frozenset, _AtomUnionBase))


def _snapshot_ignore_key(value: Any, seen: set[int]) -> Any:
    """Snapshot mutable containers inside `ignore_keys` so post-init mutations cannot desync state."""
    if value is None or value is MISSING:
        return value
    t = type(value)
    if t in _EXACT_IMMUTABLE_SCALAR_TYPES:
        return value
    if t is bytearray:
        return bytes(value)
    vid = id(value)
    if vid in seen:
        return value
    seen.add(vid)
    try:
        if t is tuple:
            return tuple(_snapshot_ignore_key(v, seen) for v in value)
        if _is_namedtuple(value):
            return t(*(_snapshot_ignore_key(v, seen) for v in value))
        if t is list:
            return [_snapshot_ignore_key(v, seen) for v in value]
        if t is dict:
            return {_snapshot_ignore_key(k, seen): _snapshot_ignore_key(v, seen) for k, v in value.items()}
        if t is set:
            return {_snapshot_ignore_key(v, seen) for v in value}
        if t is frozenset:
            return frozenset(_snapshot_ignore_key(v, seen) for v in value)
        return value
    finally:
        seen.discard(vid)


def _type_id(value: Any) -> tuple[str, str]:
    cls = type(value)
    return (cls.__module__, cls.__qualname__)


def _encode_int(value: int) -> bytes:
    byte_len = ((value + (value < 0)).bit_length() + 8) // 8
    raw = value.to_bytes(byte_len, 'big', signed=True)
    return _TAG_INT + _PACK_U64(len(raw)) + raw


def _encode_str(value: str) -> bytes:
    raw = value.encode('utf-8', errors='surrogatepass')
    return _TAG_STR + _PACK_U64(len(raw)) + raw


@lru_cache(maxsize=256)
def _encoded_type_prefix(module: str, qualname: str) -> bytes:
    return _TAG_TYPED_CONTAINER + _encode_str(module) + _encode_str(qualname)


def _finalize_digest(h: Hasher) -> bytes:
    digest = h.digest()
    if not isinstance(digest, bytes):
        raise TypeError(f"Hasher.digest() must return bytes, got {type(digest).__name__}")
    return digest


def _format_atom(value: Any) -> str:
    return _REPR.repr(value)


def _check_bool(value: Any, name: str) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be bool, got {type(value).__name__}")


def _raise_unsupported(value: Any) -> Any:
    raise _UnsupportedTypeError(
        f"Unsupported type for Equivalence: {type(value).__name__}; pass a normalizer= to project it."
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Equivalence:
    """Declarative, immutable specification defining structural atom equivalence.

    A single normalization pipeline backs four symmetric operations:
    `equal()` (short-circuiting, 0%-collision equality), `canonicalize()` (exact
    immutable tuple keys), `fingerprint()` (versioned streaming TLV digest), and
    `fingerprint_hex()` (lowercase hexadecimal digest string).

    Hardwired invariants guarantee every `Equivalence` is reflexive, symmetric,
    and transitive: `bool` is always distinct from `int`/`float`, `-0.0` always
    canonicalizes to `+0.0`, `NaN` always matches `NaN`, and duplicate normalized
    mapping keys always raise `ValueError`.
    """

    sequence_mode: SequenceMode = SequenceMode.ORDERED
    """Ordering and multiplicity rule for `list` and plain `tuple` sequences (`NamedTuple` always keeps order)."""

    ordered_mappings: bool = False
    """If `True`, mapping entry order participates in equivalence and fingerprinting."""

    case_sensitive: bool = True
    """If `False`, string values are normalized via `str.casefold()`."""

    key_case_sensitive: bool | None = None
    """Case-sensitivity override for mapping keys; `None` inherits `case_sensitive`."""

    ignore_keys: Iterable[Any] = field(default=(), compare=False)
    """Non-`str`/`bytes` iterable of mapping keys to ignore, normalized in key context without Python `bool`/`int`
    conflation (for example, `[1, True]` keeps both keys distinct). Equality and hashing compare the canonicalized set.
    """

    ignore_none_values: bool = False
    """If `True`, mapping entries whose post-`normalizer` value is `None` are dropped (lists are unaffected)."""

    strict_numeric_types: bool = True
    """If `False`, finite integral `float` values unify with equal `int` values (`1 == 1.0`, never `bool`)."""

    strict_container_types: bool = True
    """If `False`, container kinds ignore subclass/concrete type identity (`list == tuple`, `dict == OrderedDict`).
    `NamedTuple` always preserves its type id and field order.
    """

    float_precision: int | None = None
    """Optional non-negative decimal precision using transitive IEEE-754 banker's rounding (`round(v, n)`)."""

    normalizer: Callable[[Any], Any] | None = None
    """Optional pure, deterministic, non-mutating projection invoked at most once per visited node on entry."""

    _effective_key_case_sensitive: bool = field(init=False, repr=False, compare=False)
    _canonical_ignore_keys: frozenset[Any] = field(init=False, repr=False, compare=True)
    _ignored_str_keys: frozenset[str] = field(init=False, repr=False, compare=False)
    _has_mapping_filter: bool = field(init=False, repr=False, compare=False)
    _has_str_key_norm: bool = field(init=False, repr=False, compare=False)

    STRICT: ClassVar['Equivalence']
    """Strict preset (`Equivalence()`): strict numeric and container types, unordered mappings, ordered sequences."""

    JSON: ClassVar['Equivalence']
    """JSON-value preset (`strict_numeric_types=False`, `strict_container_types=False`), keeping `bool` distinct."""

    def _validate_options(self) -> None:
        if not isinstance(self.sequence_mode, SequenceMode):
            raise TypeError(f"sequence_mode must be SequenceMode, got {type(self.sequence_mode).__name__}")
        _check_bool(self.ordered_mappings, 'ordered_mappings')
        _check_bool(self.case_sensitive, 'case_sensitive')
        if self.key_case_sensitive is not None:
            _check_bool(self.key_case_sensitive, 'key_case_sensitive')
        _check_bool(self.ignore_none_values, 'ignore_none_values')
        _check_bool(self.strict_numeric_types, 'strict_numeric_types')
        _check_bool(self.strict_container_types, 'strict_container_types')

        if self.float_precision is not None:
            if isinstance(self.float_precision, bool) or not isinstance(self.float_precision, int):
                raise TypeError(
                    f"float_precision must be int or None (not bool), got {type(self.float_precision).__name__}"
                )
            if self.float_precision < 0:
                raise ValueError(f"float_precision must be >= 0, got {self.float_precision}")

        if self.normalizer is not None and not callable(self.normalizer):
            raise TypeError(f"normalizer must be callable or None, got {type(self.normalizer).__name__}")

    def _coerce_ignore_keys(self) -> tuple[Any, ...]:
        if isinstance(self.ignore_keys, (str, bytes, bytearray)):
            raise TypeError('ignore_keys must be a non-string iterable of keys, not str/bytes.')
        if not isinstance(self.ignore_keys, Iterable):
            raise TypeError(f"ignore_keys must be iterable, got {type(self.ignore_keys).__name__}")
        return tuple(_snapshot_ignore_key(k, set()) for k in self.ignore_keys)

    def __post_init__(self) -> None:
        """Validate configuration fields and precompute normalized lookup state."""
        self._validate_options()
        raw_keys = self._coerce_ignore_keys()
        object.__setattr__(self, 'ignore_keys', raw_keys)

        eff_key_cs = self.case_sensitive if self.key_case_sensitive is None else self.key_case_sensitive
        object.__setattr__(self, '_effective_key_case_sensitive', eff_key_cs)
        object.__setattr__(self, '_canonical_ignore_keys', frozenset())
        object.__setattr__(self, '_ignored_str_keys', frozenset())
        object.__setattr__(self, '_has_mapping_filter', False)
        object.__setattr__(self, '_has_str_key_norm', (not eff_key_cs) or (self.normalizer is not None))

        if raw_keys:
            norm_memo: dict[int, Any] | None = {} if self.normalizer is not None else None
            keep_alive: list[Any] = []
            canon_ignored = frozenset(
                self._canon_node(k, eff_key_cs, set(), {}, keep_alive, norm_memo) for k in raw_keys
            )
            ignored_strs = frozenset(ck[1] for ck in canon_ignored if ck[0] == 'str')
            object.__setattr__(self, '_canonical_ignore_keys', canon_ignored)
            object.__setattr__(self, '_ignored_str_keys', ignored_strs)
            object.__setattr__(self, '_has_mapping_filter', bool(canon_ignored) or self.ignore_none_values)
        else:
            object.__setattr__(self, '_has_mapping_filter', self.ignore_none_values)

    def __repr__(self) -> str:
        """Return a concise, bounded representation naming presets or non-default fields."""
        if self.normalizer is None:
            strict = getattr(Equivalence, 'STRICT', None)
            json_eq = getattr(Equivalence, 'JSON', None)
            if strict is not None and self == strict:
                return 'Equivalence.STRICT'
            if json_eq is not None and self == json_eq:
                return 'Equivalence.JSON'
        parts: list[str] = []
        if self.sequence_mode is not SequenceMode.ORDERED:
            parts.append(f"sequence_mode={self.sequence_mode!r}")
        if self.ordered_mappings:
            parts.append('ordered_mappings=True')
        if not self.case_sensitive:
            parts.append('case_sensitive=False')
        if self.key_case_sensitive is not None:
            parts.append(f"key_case_sensitive={self.key_case_sensitive!r}")
        if self._canonical_ignore_keys:
            parts.append(f"ignore_keys={_format_atom(self.ignore_keys)}")
        if self.ignore_none_values:
            parts.append('ignore_none_values=True')
        if not self.strict_numeric_types:
            parts.append('strict_numeric_types=False')
        if not self.strict_container_types:
            parts.append('strict_container_types=False')
        if self.float_precision is not None:
            parts.append(f"float_precision={self.float_precision!r}")
        if self.normalizer is not None:
            parts.append(f"normalizer={_format_atom(self.normalizer)}")
        return f"Equivalence({', '.join(parts)})"

    def replace(self, **changes: Any) -> 'Equivalence':
        """Return a new `Equivalence` with the specified fields replaced.

        Args:
            **changes: Field overrides matching `Equivalence` keyword arguments.

        Returns:
            A validated `Equivalence` instance with the requested overrides applied.

        Raises:
            TypeError: If an unknown field or invalid option type is supplied.
            ValueError: If an option value fails validation (for example, negative `float_precision`).
        """
        return dc_replace(self, **changes)

    def _norm_once(self, raw: Any, norm_memo: dict[int, Any], keep_alive: list[Any]) -> Any:
        rid = id(raw)
        cached = norm_memo.get(rid, _UNSET)
        if cached is not _UNSET:
            return cached
        norm = self.normalizer
        assert norm is not None
        node = norm(raw)
        norm_memo[rid] = node
        keep_alive.append(raw)
        return node

    def _normalize_float(self, value: float) -> tuple[Any, ...]:
        if math.isnan(value):
            return _CANON_NAN
        if math.isinf(value):
            return ('float', value)
        if self.float_precision is not None:
            value = round(value, self.float_precision)
        if value == 0.0:
            value = 0.0
        if not self.strict_numeric_types and isinstance(value, float) and value.is_integer():
            return ('int', int(value))
        return ('float', value)

    def _canon_node(
        self,
        raw: Any,
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        raw_is_c = _is_container(raw)
        track_raw = raw_is_c or norm_memo is not None
        raw_id = 0
        if track_raw:
            raw_id = id(raw)
            if raw_id in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get((raw_id, active_cs))
            if cached is not None:
                return cached

        node = self._norm_once(raw, norm_memo, keep_alive) if norm_memo is not None else raw
        added_norm = (node is not raw) and _is_container(node)
        pin_raw = raw_is_c or added_norm
        node_id = id(node) if added_norm else 0
        if added_norm and node_id in ancestors:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if pin_raw:
            ancestors.add(raw_id)
        if added_norm:
            ancestors.add(node_id)
        try:
            result = self._canon_dispatch(node, active_cs, ancestors, memo, keep_alive, norm_memo)
        finally:
            if added_norm:
                ancestors.discard(node_id)
            if pin_raw:
                ancestors.discard(raw_id)

        if pin_raw:
            memo[(raw_id, active_cs)] = result
            keep_alive.append(raw)
        return result

    def _canon_mapping(
        self,
        node: Mapping[Any, Any],
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        seen_keys: set[tuple[Any, ...]] = set()
        entries: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
        for raw_k, raw_v in node.items():
            ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, memo, keep_alive, norm_memo)
            if ck in self._canonical_ignore_keys:
                continue
            cv = self._canon_node(raw_v, active_cs, ancestors, memo, keep_alive, norm_memo)
            if self.ignore_none_values and cv is _CANON_NONE:
                continue
            if ck in seen_keys:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen_keys.add(ck)
            entries.append((ck, cv))
        inner = ('odict', tuple(entries)) if self.ordered_mappings else ('dict', frozenset(entries))
        return ('typed', _type_id(node), inner) if self.strict_container_types else inner

    def _canon_sequence(
        self,
        node: list[Any] | tuple[Any, ...],
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        items = [self._canon_node(v, active_cs, ancestors, memo, keep_alive, norm_memo) for v in node]
        if self.sequence_mode is SequenceMode.ORDERED:
            inner: tuple[Any, ...] = ('seq', tuple(items))
        elif self.sequence_mode is SequenceMode.MULTISET:
            inner = ('multiset', frozenset(Counter(items).items()))
        else:
            inner = ('set', frozenset(items))
        return ('typed', _type_id(node), inner) if self.strict_container_types else inner

    def _canon_dispatch(
        self,
        node: Any,
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        if node is None:
            return _CANON_NONE
        if node is MISSING:
            return _CANON_MISSING
        t = type(node)
        if t is bool:
            return _CANON_TRUE if node else _CANON_FALSE
        if t is int:
            return ('int', node)
        if t is float:
            return self._normalize_float(node)
        if t is str:
            return ('str', node if active_cs else node.casefold())
        if t in (bytes, bytearray):
            return ('bytes', bytes(node))
        if t is dict:
            return self._canon_mapping(node, active_cs, ancestors, memo, keep_alive, norm_memo)
        if t is list or t is tuple:
            return self._canon_sequence(node, active_cs, ancestors, memo, keep_alive, norm_memo)
        if t is set or t is frozenset:
            inner = (
                'py_set',
                frozenset(self._canon_node(v, active_cs, ancestors, memo, keep_alive, norm_memo) for v in node),
            )
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        if isinstance(node, _AtomUnionBase):
            return (
                'atom_union',
                frozenset(self._canon_node(v, active_cs, ancestors, memo, keep_alive, norm_memo) for v in node),
            )
        if _is_namedtuple(node):
            return (
                'namedtuple',
                _type_id(node),
                tuple(self._canon_node(v, active_cs, ancestors, memo, keep_alive, norm_memo) for v in node),
            )
        if isinstance(node, (list, tuple)):
            return self._canon_sequence(node, active_cs, ancestors, memo, keep_alive, norm_memo)
        if isinstance(node, (set, frozenset)):
            inner = (
                'py_set',
                frozenset(self._canon_node(v, active_cs, ancestors, memo, keep_alive, norm_memo) for v in node),
            )
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        if isinstance(node, Mapping):
            return self._canon_mapping(node, active_cs, ancestors, memo, keep_alive, norm_memo)
        return _raise_unsupported(node)

    def canonicalize(self, value: Any) -> tuple[Any, ...]:
        """Return an exact, immutable, hashable canonical tuple with 0% collision risk.

        Args:
            value: Supported value (or custom value projected by `normalizer`).

        Returns:
            An immutable, hashable tuple representing the canonical equivalence class.

        Raises:
            TypeError: If an unsupported value type is encountered.
            ValueError: If a circular reference or duplicate normalized mapping key is found.
        """
        norm_memo: dict[int, Any] | None = {} if self.normalizer is not None else None
        return self._canon_node(value, self.case_sensitive, set(), {}, [], norm_memo)

    def _strict_canon_mapping(
        self,
        node: Mapping[Any, Any],
        ancestors: set[int],
        memo: dict[int, tuple[Any, ...]],
        key_canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        seen_keys: set[tuple[Any, ...]] = set()
        entries: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
        canon_ignore = self._canonical_ignore_keys
        eff_key_cs = self._effective_key_case_sensitive
        for raw_k, raw_v in node.items():
            strict_ck = self._strict_canon_node(raw_k, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
            is_ignored = False
            if canon_ignore:
                try:
                    eq_ck = self._canon_node(raw_k, eff_key_cs, ancestors, key_canon_memo, keep_alive, norm_memo)
                except (_UnsupportedTypeError, ValueError):
                    is_ignored = False
                else:
                    is_ignored = eq_ck in canon_ignore
            if is_ignored:
                try:
                    strict_cv = self._strict_canon_node(raw_v, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
                except (_UnsupportedTypeError, ValueError):
                    strict_cv = _CANON_IGNORED_OPAQUE
            else:
                strict_cv = self._strict_canon_node(raw_v, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
            if strict_ck in seen_keys:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen_keys.add(strict_ck)
            entries.append((strict_ck, strict_cv))
        return ('typed', _type_id(node), ('dict', frozenset(entries)))

    def _strict_canon_dispatch(
        self,
        node: Any,
        ancestors: set[int],
        memo: dict[int, tuple[Any, ...]],
        key_canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        if node is None:
            return _CANON_NONE
        if node is MISSING:
            return _CANON_MISSING
        t = type(node)
        if t is bool:
            return _CANON_TRUE if node else _CANON_FALSE
        if t is int:
            return ('int', node)
        if t is float:
            if math.isnan(node):
                return _CANON_NAN
            return ('float', 0.0 if node == 0.0 else node)
        if t is str:
            return ('str', node)
        if t in (bytes, bytearray):
            return ('bytes', bytes(node))
        if t is dict:
            return self._strict_canon_mapping(node, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        if t is list or t is tuple:
            items = tuple(
                self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
            )
            return ('typed', _type_id(node), ('seq', items))
        if t is set or t is frozenset:
            items_set = frozenset(
                self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
            )
            return ('typed', _type_id(node), ('py_set', items_set))
        if isinstance(node, _AtomUnionBase):
            return (
                'atom_union',
                frozenset(
                    self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
                ),
            )
        if _is_namedtuple(node):
            items = tuple(
                self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
            )
            return ('namedtuple', _type_id(node), items)
        if isinstance(node, (list, tuple)):
            items = tuple(
                self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
            )
            return ('typed', _type_id(node), ('seq', items))
        if isinstance(node, (set, frozenset)):
            items_set = frozenset(
                self._strict_canon_node(v, ancestors, memo, key_canon_memo, keep_alive, norm_memo) for v in node
            )
            return ('typed', _type_id(node), ('py_set', items_set))
        if isinstance(node, Mapping):
            return self._strict_canon_mapping(node, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        return _raise_unsupported(node)

    def _strict_canon_projected(
        self,
        raw: Any,
        raw_id: int,
        ancestors: set[int],
        memo: dict[int, tuple[Any, ...]],
        key_canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any],
    ) -> tuple[Any, ...]:
        proj = self._norm_once(raw, norm_memo, keep_alive)
        if proj is raw:
            return _raise_unsupported(raw)
        added_norm = _is_container(proj)
        proj_id = id(proj) if added_norm else 0
        if added_norm and proj_id in ancestors:
            raise ValueError('Circular reference detected during equivalence evaluation')
        ancestors.add(raw_id)
        if added_norm:
            ancestors.add(proj_id)
        try:
            inner = self._strict_canon_dispatch(proj, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        finally:
            if added_norm:
                ancestors.discard(proj_id)
            ancestors.discard(raw_id)
        result = ('projected', _type_id(raw), inner)
        memo[raw_id] = result
        keep_alive.append(raw)
        return result

    def _strict_canon_node(
        self,
        raw: Any,
        ancestors: set[int],
        memo: dict[int, tuple[Any, ...]],
        key_canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> tuple[Any, ...]:
        raw_is_c = _is_container(raw)
        raw_id = id(raw) if (raw_is_c or norm_memo is not None) else 0
        if raw_is_c or norm_memo is not None:
            if raw_id in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get(raw_id)
            if cached is not None:
                return cached
        if not raw_is_c and not _is_supported_value(raw):
            if norm_memo is None:
                return _raise_unsupported(raw)
            return self._strict_canon_projected(raw, raw_id, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        if raw_is_c:
            ancestors.add(raw_id)
        try:
            result = self._strict_canon_dispatch(raw, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        except _UnsupportedTypeError:
            if norm_memo is None or not raw_is_c:
                raise
            ancestors.discard(raw_id)
            return self._strict_canon_projected(raw, raw_id, ancestors, memo, key_canon_memo, keep_alive, norm_memo)
        finally:
            if raw_is_c:
                ancestors.discard(raw_id)
        if raw_is_c:
            memo[raw_id] = result
            keep_alive.append(raw)
        return result

    def _strict_canonicalize(self, value: Any) -> tuple[Any, ...]:
        """Canonicalize a representative strictly while tolerating this spec's `normalizer` and `ignore_keys`."""
        norm_memo: dict[int, Any] | None = {} if self.normalizer is not None else None
        return self._strict_canon_node(value, set(), {}, {}, [], norm_memo)

    def _resolve_hasher_factory(
        self,
        digest_size: int | None,
        hasher: HasherFactory | None,
    ) -> HasherFactory:
        if hasher is not None:
            if digest_size is not None:
                raise ValueError('Cannot specify digest_size together with a custom hasher factory.')
            if not callable(hasher):
                raise TypeError(f"hasher must be callable or None, got {type(hasher).__name__}")
            return hasher
        size = 32 if digest_size is None else digest_size
        if isinstance(size, bool) or not isinstance(size, int):
            raise TypeError(f"digest_size must be int or None (not bool), got {type(size).__name__}")
        if not 1 <= size <= 64:
            raise ValueError(f"digest_size must be between 1 and 64, got {size}")
        return lambda: hashlib.blake2b(digest_size=size, person=_BLAKE2B_PERSON)

    def _write_scalar(self, node: Any, active_cs: bool, out: Callable[[bytes], None]) -> bool:
        if node is None:
            out(_TAG_NONE)
            return True
        if node is MISSING:
            out(_TAG_MISSING)
            return True
        t = type(node)
        if t is bool:
            out(_TAG_TRUE if node else _TAG_FALSE)
            return True
        if t is int:
            out(_encode_int(node))
            return True
        if t is float:
            canon_f = self._normalize_float(node)
            if canon_f is _CANON_NAN:
                out(_TAG_NAN)
            elif canon_f[0] == 'int':
                out(_encode_int(canon_f[1]))
            else:
                out(_TAG_FLOAT + _PACK_F64(canon_f[1]))
            return True
        if t is str:
            raw_s = (node if active_cs else node.casefold()).encode('utf-8', errors='surrogatepass')
            if len(raw_s) >= _STREAM_CHUNK_THRESHOLD:
                out(_TAG_STR + _PACK_U64(len(raw_s)))
                out(raw_s)
            else:
                out(_TAG_STR + _PACK_U64(len(raw_s)) + raw_s)
            return True
        if t in (bytes, bytearray):
            raw_b = bytes(node) if t is bytearray else node
            if len(raw_b) >= _STREAM_CHUNK_THRESHOLD:
                out(_TAG_BYTES + _PACK_U64(len(raw_b)))
                out(raw_b)
            else:
                out(_TAG_BYTES + _PACK_U64(len(raw_b)) + raw_b)
            return True
        return False

    def _hash_scalar_or_container(
        self,
        raw: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        out: Callable[[bytes], None],
    ) -> bool:
        """Write TLV frame via `out()`. Return `False` if an unordered element digest was emitted."""
        raw_is_c = _is_container(raw)
        track_raw = raw_is_c or norm_memo is not None
        raw_id = 0
        if track_raw:
            raw_id = id(raw)
            if raw_id in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get((raw_id, active_cs))
            if cached is not None:
                out(_TAG_CONTAINER_DIGEST + cached)
                return False

        node = self._norm_once(raw, norm_memo, keep_alive) if norm_memo is not None else raw
        added_norm = (node is not raw) and _is_container(node)
        pin_raw = raw_is_c or added_norm
        node_id = id(node) if added_norm else 0
        if added_norm and node_id in ancestors:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if pin_raw:
            ancestors.add(raw_id)
        if added_norm:
            ancestors.add(node_id)
        try:
            if self._write_scalar(node, active_cs, out):
                return True
            if not _is_container(node):
                _raise_unsupported(node)
            h = factory()
            self._write_container(
                node, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, h.update
            )
            digest = _finalize_digest(h)
            memo[(raw_id, active_cs)] = digest
            keep_alive.append(raw)
        finally:
            if added_norm:
                ancestors.discard(node_id)
            if pin_raw:
                ancestors.discard(raw_id)

        out(_TAG_CONTAINER_DIGEST + digest)
        return False

    def _write_type_prefix(self, node: Any, write: Callable[[bytes], None]) -> None:
        if self.strict_container_types:
            cls = type(node)
            write(_encoded_type_prefix(cls.__module__, cls.__qualname__))

    def _write_sequence(
        self,
        node: list[Any] | tuple[Any, ...],
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        write: Callable[[bytes], None],
    ) -> None:
        self._write_type_prefix(node, write)
        if self.sequence_mode is SequenceMode.ORDERED:
            write(_TAG_SEQ + _PACK_U64(len(node)))
            for v in node:
                self._hash_scalar_or_container(
                    v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write
                )
            return
        child_digests = [
            self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo) for v in node
        ]
        if self.sequence_mode is SequenceMode.SET:
            child_digests = sorted(set(child_digests))
            tag = _TAG_SET
        else:
            child_digests.sort()
            tag = _TAG_MULTISET
        write(tag + _PACK_U64(len(child_digests)))
        for d in child_digests:
            write(d)

    def _encode_mapping_key(
        self,
        raw_k: Any,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        factory: HasherFactory,
    ) -> tuple[bool, bytes, tuple[Any, ...] | None] | None:
        eff_key_cs = self._effective_key_case_sensitive
        canon_ignore = self._canonical_ignore_keys
        ignored_strs = self._ignored_str_keys
        ck: tuple[Any, ...] | None = None
        if norm_memo is None:
            tk = type(raw_k)
            if tk is str:
                nk = raw_k if eff_key_cs else raw_k.casefold()
                if ignored_strs and nk in ignored_strs:
                    return None
                return True, _encode_str(nk), ck
            if tk is int:
                if canon_ignore and ('int', raw_k) in canon_ignore:
                    return None
                return True, _encode_int(raw_k), ck
            if canon_ignore:
                ck = self._canon_node(raw_k, eff_key_cs, ancestors, canon_memo, keep_alive, norm_memo)
                if ck in canon_ignore:
                    return None
        elif canon_ignore:
            ck = self._canon_node(raw_k, eff_key_cs, ancestors, canon_memo, keep_alive, norm_memo)
            if ck in canon_ignore:
                return None
        k_chunks: list[bytes] = []
        exact = self._hash_scalar_or_container(
            raw_k, eff_key_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, k_chunks.append
        )
        k_bytes = k_chunks[0] if len(k_chunks) == 1 else b''.join(k_chunks)
        return exact, k_bytes, ck

    def _record_unique_key(
        self,
        raw_k: Any,
        k_bytes: bytes,
        exact: bool,
        ck: tuple[Any, ...] | None,
        ancestors: set[int],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        seen_exact: set[bytes],
        seen_containers: dict[bytes, list[tuple[Any, tuple[Any, ...] | None]]],
    ) -> bool:
        if exact:
            if k_bytes in seen_exact:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen_exact.add(k_bytes)
            return False
        bucket = seen_containers.get(k_bytes)
        if bucket is None:
            seen_containers[k_bytes] = [(raw_k, ck)]
            return False
        eff_key_cs = self._effective_key_case_sensitive
        resolved_ck = (
            self._canon_node(raw_k, eff_key_cs, ancestors, canon_memo, keep_alive, norm_memo) if ck is None else ck
        )
        for idx, (prev_k, prev_ck) in enumerate(bucket):
            if prev_ck is None:
                prev_ck = self._canon_node(prev_k, eff_key_cs, ancestors, canon_memo, keep_alive, norm_memo)
                bucket[idx] = (prev_k, prev_ck)
            if prev_ck == resolved_ck:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
        bucket.append((raw_k, resolved_ck))
        return True

    def _write_mapping(
        self,
        node: Mapping[Any, Any],
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        write: Callable[[bytes], None],
    ) -> None:
        self._write_type_prefix(node, write)
        ignore_none = self.ignore_none_values
        seen_exact: set[bytes] = set()
        seen_containers: dict[bytes, list[tuple[Any, tuple[Any, ...] | None]]] = {}
        has_k_collision = False
        entries: list[tuple[bytes, Any]] = []

        for raw_k, raw_v in node.items():
            encoded_key = self._encode_mapping_key(raw_k, ancestors, memo, canon_memo, keep_alive, norm_memo, factory)
            if encoded_key is None:
                continue
            exact, k_bytes, ck = encoded_key

            if ignore_none:
                if norm_memo is None:
                    if raw_v is None:
                        continue
                else:
                    if id(raw_v) in ancestors:
                        raise ValueError('Circular reference detected during equivalence evaluation')
                    if self._norm_once(raw_v, norm_memo, keep_alive) is None:
                        continue

            if self._record_unique_key(
                raw_k, k_bytes, exact, ck, ancestors, canon_memo, keep_alive, norm_memo, seen_exact, seen_containers
            ):
                has_k_collision = True
            entries.append((k_bytes, raw_v))

        if self.ordered_mappings or not has_k_collision:
            if self.ordered_mappings:
                write(_TAG_ODICT + _PACK_U64(len(entries)))
            else:
                entries.sort(key=itemgetter(0))
                write(_TAG_DICT + _PACK_U64(len(entries)))
            for k_bytes, raw_v in entries:
                write(_TAG_ENTRY + k_bytes)
                self._hash_scalar_or_container(
                    raw_v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write
                )
            return

        # Rare key-digest collision: materialize value bytes for tied keys so ordering stays deterministic.
        sortable: list[tuple[bytes, bytes, bytes | None, Any]] = []
        for k_bytes, raw_v in entries:
            bucket = seen_containers.get(k_bytes)
            if bucket is not None and len(bucket) > 1:
                v_chunks: list[bytes] = []
                self._hash_scalar_or_container(
                    raw_v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, v_chunks.append
                )
                v_bytes = v_chunks[0] if len(v_chunks) == 1 else b''.join(v_chunks)
                sortable.append((k_bytes, v_bytes, v_bytes, raw_v))
            else:
                sortable.append((k_bytes, b'', None, raw_v))
        sortable.sort(key=itemgetter(0, 1))
        write(_TAG_DICT + _PACK_U64(len(entries)))
        for k_bytes, _sort_v, v_bytes, raw_v in sortable:
            write(_TAG_ENTRY + k_bytes)
            if v_bytes is not None:
                write(v_bytes)
            else:
                self._hash_scalar_or_container(
                    raw_v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write
                )

    def _write_container(
        self,
        node: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
        write: Callable[[bytes], None],
    ) -> None:
        t = type(node)
        if t is dict:
            self._write_mapping(node, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write)
            return
        if t is list or t is tuple:
            self._write_sequence(node, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write)
            return
        if t is set or t is frozenset:
            self._write_type_prefix(node, write)
            digests = sorted(
                {
                    self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo)
                    for v in node
                }
            )
            write(_TAG_PY_SET + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if isinstance(node, _AtomUnionBase):
            digests = sorted(
                {
                    self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo)
                    for v in node
                }
            )
            write(_TAG_ATOM_UNION + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if _is_namedtuple(node):
            mod, qual = _type_id(node)
            write(_TAG_NAMED_TUPLE + _encode_str(mod) + _encode_str(qual) + _PACK_U64(len(node)))
            for v in node:
                self._hash_scalar_or_container(
                    v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write
                )
            return
        if isinstance(node, (list, tuple)):
            self._write_sequence(node, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write)
            return
        if isinstance(node, (set, frozenset)):
            self._write_type_prefix(node, write)
            digests = sorted(
                {
                    self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo)
                    for v in node
                }
            )
            write(_TAG_PY_SET + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if isinstance(node, Mapping):
            self._write_mapping(node, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, write)
            return
        _raise_unsupported(node)  # pragma: no cover

    def _child_digest(
        self,
        raw: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> bytes:
        h = factory()
        self._hash_scalar_or_container(
            raw, active_cs, factory, ancestors, memo, canon_memo, keep_alive, norm_memo, h.update
        )
        return _finalize_digest(h)

    def fingerprint(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> bytes:
        """Return a deterministic, versioned streaming TLV digest.

        Uses `FORMAT_VERSION = 1` content-canonical framing (not RFC 8785 JCS)
        and is not bound to this `Equivalence` configuration; namespace cache
        keys explicitly when mixing specifications. The default BLAKE2b factory
        injects `person=b'mt.eq.v1'`; a custom `hasher=` omits that
        personalization and owns its own domain/version separation.

        Args:
            value: Supported value (or custom value projected by `normalizer`).
            digest_size: BLAKE2b digest length in bytes (`1..64`, default `32`).
                Mutually exclusive with `hasher`.
            hasher: Optional zero-argument factory returning a fixed-width `Hasher`.

        Returns:
            Binary digest bytes.

        Raises:
            TypeError: If an unsupported value type, invalid `digest_size`/`hasher` type,
                or non-`bytes` return value from `Hasher.digest()` is encountered.
            ValueError: If `digest_size` is out of range, both `digest_size` and `hasher`
                are supplied, or a circular reference / duplicate normalized key is found.
        """
        factory = self._resolve_hasher_factory(digest_size, hasher)
        h = factory()
        norm_memo: dict[int, Any] | None = {} if self.normalizer is not None else None
        self._hash_scalar_or_container(value, self.case_sensitive, factory, set(), {}, {}, [], norm_memo, h.update)
        return _finalize_digest(h)

    def fingerprint_hex(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> str:
        """Return `fingerprint()` encoded as a lowercase hexadecimal string.

        Args:
            value: Supported value (or custom value projected by `normalizer`).
            digest_size: BLAKE2b digest length in bytes (`1..64`, default `32`).
                Mutually exclusive with `hasher`.
            hasher: Optional zero-argument factory returning a fixed-width `Hasher`.

        Returns:
            Lowercase hexadecimal digest string.

        Raises:
            TypeError: Same as `fingerprint()`.
            ValueError: Same as `fingerprint()`.
        """
        return self.fingerprint(value, digest_size=digest_size, hasher=hasher).hex()

    def _eq_nodes(
        self,
        raw_l: Any,
        raw_r: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo_l: dict[int, Any] | None,
        norm_memo_r: dict[int, Any] | None,
    ) -> bool:
        l_is_c = _is_container(raw_l)
        r_is_c = _is_container(raw_r)
        l_track = l_is_c or norm_memo_l is not None
        r_track = r_is_c or norm_memo_r is not None
        if l_track and id(raw_l) in anc_l:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if r_track and id(raw_r) in anc_r:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if l_track and r_track:
            cached = eq_memo.get((id(raw_l), id(raw_r), active_cs))
            if cached is not None:
                return cached

        left = self._norm_once(raw_l, norm_memo_l, keep_alive) if norm_memo_l is not None else raw_l
        right = self._norm_once(raw_r, norm_memo_r, keep_alive) if norm_memo_r is not None else raw_r

        l_added_norm = (left is not raw_l) and _is_container(left)
        r_added_norm = (right is not raw_r) and _is_container(right)
        l_pin = l_is_c or l_added_norm
        r_pin = r_is_c or r_added_norm
        l_raw_id = id(raw_l) if l_pin else 0
        r_raw_id = id(raw_r) if r_pin else 0
        l_norm_id = id(left) if l_added_norm else 0
        r_norm_id = id(right) if r_added_norm else 0
        if l_added_norm and l_norm_id in anc_l:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if r_added_norm and r_norm_id in anc_r:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if l_pin:
            anc_l.add(l_raw_id)
        if r_pin:
            anc_r.add(r_raw_id)
        if l_added_norm:
            anc_l.add(l_norm_id)
        if r_added_norm:
            anc_r.add(r_norm_id)
        try:
            res = self._eq_dispatch(
                left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
            )
        finally:
            if l_added_norm:
                anc_l.discard(l_norm_id)
            if r_added_norm:
                anc_r.discard(r_norm_id)
            if l_pin:
                anc_l.discard(l_raw_id)
            if r_pin:
                anc_r.discard(r_raw_id)

        if l_pin and r_pin:
            eq_memo[(l_raw_id, r_raw_id, active_cs)] = res
            keep_alive.append(raw_l)
            keep_alive.append(raw_r)
        return res

    def _eq_numbers(self, left: int | float, right: int | float) -> bool:
        tl, tr = type(left), type(right)
        if tl is int and tr is int:
            return left == right
        if self.strict_numeric_types and tl is not tr:
            return False
        cl = ('int', left) if tl is int else self._normalize_float(left)
        cr = ('int', right) if tr is int else self._normalize_float(right)
        return cl == cr

    def _eq_sequences(
        self,
        left: list[Any] | tuple[Any, ...],
        right: list[Any] | tuple[Any, ...],
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo_l: dict[int, Any] | None,
        norm_memo_r: dict[int, Any] | None,
    ) -> bool:
        if self.strict_container_types and type(left) is not type(right) and _type_id(left) != _type_id(right):
            return False
        if self.sequence_mode is SequenceMode.ORDERED:
            return len(left) == len(right) and all(
                self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r)
                for a, b in zip(left, right, strict=True)
            )
        if self.sequence_mode is SequenceMode.MULTISET:
            if len(left) != len(right):
                return False
            cl = Counter(self._canon_node(v, active_cs, anc_l, canon_memo, keep_alive, norm_memo_l) for v in left)
            cr = Counter(self._canon_node(v, active_cs, anc_r, canon_memo, keep_alive, norm_memo_r) for v in right)
            return cl == cr
        sl = {self._canon_node(v, active_cs, anc_l, canon_memo, keep_alive, norm_memo_l) for v in left}
        sr = {self._canon_node(v, active_cs, anc_r, canon_memo, keep_alive, norm_memo_r) for v in right}
        return sl == sr

    def _eq_mappings(
        self,
        left: Mapping[Any, Any],
        right: Mapping[Any, Any],
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo_l: dict[int, Any] | None,
        norm_memo_r: dict[int, Any] | None,
    ) -> bool:
        if self.strict_container_types and type(left) is not type(right) and _type_id(left) != _type_id(right):
            return False
        if (
            type(left) is dict
            and type(right) is dict
            and not self.ordered_mappings
            and not self._has_mapping_filter
            and not self._has_str_key_norm
            and all(type(k) is str for k in left)
            and all(type(k) is str for k in right)
        ):
            if len(left) != len(right):
                return False
            for k, lv in left.items():
                rv = right.get(k, _ABSENT)
                if rv is _ABSENT or not self._eq_nodes(
                    lv, rv, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
                ):
                    return False
            return True
        dl = self._prepare_mapping(left, anc_l, canon_memo, keep_alive, norm_memo_l)
        dr = self._prepare_mapping(right, anc_r, canon_memo, keep_alive, norm_memo_r)
        if len(dl) != len(dr):
            return False
        if self.ordered_mappings:
            return all(
                kl == kr
                and self._eq_nodes(
                    raw_vl,
                    raw_vr,
                    active_cs,
                    anc_l,
                    anc_r,
                    eq_memo,
                    canon_memo,
                    keep_alive,
                    norm_memo_l,
                    norm_memo_r,
                )
                for (kl, raw_vl), (kr, raw_vr) in zip(dl.items(), dr.items(), strict=True)
            )
        if dl.keys() != dr.keys():
            return False
        for k, raw_vl in dl.items():
            if not self._eq_nodes(
                raw_vl,
                dr[k],
                active_cs,
                anc_l,
                anc_r,
                eq_memo,
                canon_memo,
                keep_alive,
                norm_memo_l,
                norm_memo_r,
            ):
                return False
        return True

    def _eq_dispatch_containers(
        self,
        left: Any,
        right: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo_l: dict[int, Any] | None,
        norm_memo_r: dict[int, Any] | None,
    ) -> bool:
        tl, tr = type(left), type(right)
        if tl is dict and tr is dict:
            return self._eq_mappings(
                left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
            )
        if (tl is list or tl is tuple) and (tr is list or tr is tuple):
            return self._eq_sequences(
                left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
            )
        if (tl is set or tl is frozenset) and (tr is set or tr is frozenset):
            if self.strict_container_types and tl is not tr and _type_id(left) != _type_id(right):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo, keep_alive, norm_memo_l) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo, keep_alive, norm_memo_r) for v in right}
            return sl == sr
        if isinstance(left, _AtomUnionBase) or isinstance(right, _AtomUnionBase):
            if not (isinstance(left, _AtomUnionBase) and isinstance(right, _AtomUnionBase)):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo, keep_alive, norm_memo_l) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo, keep_alive, norm_memo_r) for v in right}
            return sl == sr
        l_nt, r_nt = _is_namedtuple(left), _is_namedtuple(right)
        if l_nt or r_nt:
            if not (l_nt and r_nt and _type_id(left) == _type_id(right) and len(left) == len(right)):
                return False
            return all(
                self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r)
                for a, b in zip(left, right, strict=True)
            )
        if isinstance(left, (list, tuple)) or isinstance(right, (list, tuple)):
            if not (isinstance(left, (list, tuple)) and isinstance(right, (list, tuple))):
                return False
            return self._eq_sequences(
                left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
            )
        if isinstance(left, (set, frozenset)) or isinstance(right, (set, frozenset)):
            if not (isinstance(left, (set, frozenset)) and isinstance(right, (set, frozenset))):
                return False
            if self.strict_container_types and tl is not tr and _type_id(left) != _type_id(right):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo, keep_alive, norm_memo_l) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo, keep_alive, norm_memo_r) for v in right}
            return sl == sr
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            return self._eq_mappings(
                left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
            )
        return False  # pragma: no cover

    def _eq_dispatch(
        self,
        left: Any,
        right: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo_l: dict[int, Any] | None,
        norm_memo_r: dict[int, Any] | None,
    ) -> bool:
        tl, tr = type(left), type(right)
        if tl not in _EXACT_KNOWN_TYPES and left is not None and left is not MISSING and not _is_container(left):
            _raise_unsupported(left)
        if tr not in _EXACT_KNOWN_TYPES and right is not None and right is not MISSING and not _is_container(right):
            _raise_unsupported(right)
        if left is None or right is None:
            return left is None and right is None
        if left is MISSING or right is MISSING:
            return left is MISSING and right is MISSING
        if tl is bool or tr is bool:
            return tl is bool and tr is bool and left is right
        if tl in (int, float) and tr in (int, float):
            return self._eq_numbers(left, right)
        if tl is str or tr is str:
            if tl is not str or tr is not str:
                return False
            return left == right if active_cs else left.casefold() == right.casefold()
        if tl in (bytes, bytearray) or tr in (bytes, bytearray):
            return tl in (bytes, bytearray) and tr in (bytes, bytearray) and bytes(left) == bytes(right)
        return self._eq_dispatch_containers(
            left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo, keep_alive, norm_memo_l, norm_memo_r
        )

    def _prepare_mapping(
        self,
        mapping: Mapping[Any, Any],
        ancestors: set[int],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        keep_alive: list[Any],
        norm_memo: dict[int, Any] | None,
    ) -> dict[tuple[Any, ...], Any]:
        out: dict[tuple[Any, ...], Any] = {}
        ignore_none = self.ignore_none_values
        canon_ignore = self._canonical_ignore_keys
        eff_key_cs = self._effective_key_case_sensitive
        for raw_k, raw_v in mapping.items():
            ck = self._canon_node(raw_k, eff_key_cs, ancestors, canon_memo, keep_alive, norm_memo)
            if ck in canon_ignore:
                continue
            if ignore_none:
                if norm_memo is None:
                    if raw_v is None:
                        continue
                else:
                    if id(raw_v) in ancestors:
                        raise ValueError('Circular reference detected during equivalence evaluation')
                    if self._norm_once(raw_v, norm_memo, keep_alive) is None:
                        continue
            if ck in out:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            out[ck] = raw_v
        return out

    def equal(self, left: Any, right: Any) -> bool:
        """Short-circuiting structural equality with 0% collision risk.

        Args:
            left: First value to compare.
            right: Second value to compare.

        Returns:
            `True` if `left` and `right` belong to the same equivalence class.

        Raises:
            TypeError: If an unsupported value type is encountered on either side.
            ValueError: If a circular reference or duplicate normalized mapping key is found.
        """
        has_norm = self.normalizer is not None
        norm_memo_l: dict[int, Any] | None = {} if has_norm else None
        norm_memo_r: dict[int, Any] | None = {} if has_norm else None
        return self._eq_nodes(left, right, self.case_sensitive, set(), set(), {}, {}, [], norm_memo_l, norm_memo_r)


_patch_frozen_slots(Equivalence)
Equivalence.STRICT = Equivalence()
Equivalence.JSON = Equivalence(strict_numeric_types=False, strict_container_types=False)
