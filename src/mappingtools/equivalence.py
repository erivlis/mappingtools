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
from typing import Any, ClassVar, Final, Literal, Protocol, TypeAlias

from mappingtools.traversal.context import _patch_frozen_slots
from mappingtools.typing import MISSING

__all__ = [
    'FORMAT_VERSION',
    'Equivalence',
    'Hasher',
    'HasherFactory',
    'SequenceMode',
]

FORMAT_VERSION: Final[int] = 1
"""Wire-format version for streaming TLV fingerprints."""

_PACK_U64 = struct.Struct('>Q').pack
_PACK_F64 = struct.Struct('>d').pack
_BLAKE2B_PERSON: Final[bytes] = b'mt.eq.v1'
_REPR = reprlib.Repr()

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
_ABSENT: Final[object] = object()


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
    """Minimal streaming hash object protocol compatible with hashlib hashers."""

    def update(self, data: bytes, /) -> None:
        """Feed bytes into the streaming hash state."""
        ...

    def digest(self) -> bytes:
        """Return the finalized binary digest."""
        ...


HasherFactory: TypeAlias = Callable[[], Hasher]
"""Zero-argument factory producing a fresh streaming Hasher instance."""


def _is_namedtuple(value: Any) -> bool:
    return isinstance(value, tuple) and isinstance(getattr(type(value), '_fields', None), tuple)


def _is_container(value: Any) -> bool:
    return isinstance(value, (Mapping, list, tuple, set, frozenset, _AtomUnionBase))


def _is_supported_value(value: Any) -> bool:
    if value is None or value is MISSING:
        return True
    if type(value) in (bool, int, float, str, bytes, bytearray):
        return True
    return _is_container(value)


def _type_id(value: Any) -> tuple[str, str]:
    cls = type(value)
    return (cls.__module__, cls.__qualname__)


def _encode_int(value: int) -> bytes:
    byte_len = ((value + (value < 0)).bit_length() + 8) // 8
    raw = value.to_bytes(byte_len, 'big', signed=True)
    return _TAG_INT + _PACK_U64(len(raw)) + raw


def _encode_str(value: str) -> bytes:
    raw = value.encode('utf-8')
    return _TAG_STR + _PACK_U64(len(raw)) + raw


def _format_atom(value: Any) -> str:
    return _REPR.repr(value)


def _check_bool(value: Any, name: str) -> None:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be bool, got {type(value).__name__}")


def _validate_eq(eq: Any) -> 'Equivalence':
    if not isinstance(eq, Equivalence):
        raise TypeError(f"Expected Equivalence instance, got {type(eq).__name__}")
    return eq


def _validate_keep(keep: Any) -> Literal['first', 'last']:
    if keep not in ('first', 'last'):
        raise ValueError(f"keep must be 'first' or 'last', got {keep!r}")
    return keep


def _raise_unsupported(value: Any) -> Any:
    raise TypeError(f"Unsupported type for Equivalence: {type(value).__name__}; pass a normalizer= to project it.")


@dataclass(frozen=True, slots=True, kw_only=True)
class Equivalence:
    """Declarative, immutable specification defining structural atom equivalence.

    A single normalization pipeline backs four symmetric operations:
    `equal()` (short-circuiting, 0%-collision equality), `canonicalize()` (exact
    immutable tuple keys), `fingerprint()` (versioned streaming TLV digest), and
    `fingerprint_hex()` (lowercase hexadecimal digest string).
    """

    sequence_mode: SequenceMode = SequenceMode.ORDERED
    ordered_mappings: bool = False
    case_sensitive: bool = True
    key_case_sensitive: bool | None = None
    ignore_keys: frozenset[Any] = frozenset()
    ignore_none_values: bool = False
    strict_numeric_types: bool = True
    strict_container_types: bool = True
    float_precision: int | None = None
    normalizer: Callable[[Any], Any] | None = None

    _effective_key_case_sensitive: bool = field(init=False, repr=False, compare=False)
    _canonical_ignore_keys: frozenset[Any] = field(init=False, repr=False, compare=False)
    _has_mapping_filter: bool = field(init=False, repr=False, compare=False)
    _has_key_norm: bool = field(init=False, repr=False, compare=False)

    STRICT: ClassVar['Equivalence']
    JSON: ClassVar['Equivalence']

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

    def _coerce_ignore_keys(self) -> frozenset[Any]:
        if isinstance(self.ignore_keys, (str, bytes, bytearray)):
            raise TypeError('ignore_keys must be a non-string iterable of keys, not str/bytes.')
        if not isinstance(self.ignore_keys, Iterable):
            raise TypeError(f"ignore_keys must be iterable, got {type(self.ignore_keys).__name__}")
        return self.ignore_keys if isinstance(self.ignore_keys, frozenset) else frozenset(self.ignore_keys)

    def __post_init__(self) -> None:
        """Validate configuration fields and precompute normalized lookup state."""
        self._validate_options()
        frozen_keys = self._coerce_ignore_keys()
        object.__setattr__(self, 'ignore_keys', frozen_keys)

        eff_key_cs = self.case_sensitive if self.key_case_sensitive is None else self.key_case_sensitive
        object.__setattr__(self, '_effective_key_case_sensitive', eff_key_cs)
        object.__setattr__(self, '_canonical_ignore_keys', frozenset())
        object.__setattr__(self, '_has_mapping_filter', bool(frozen_keys) or self.ignore_none_values)
        object.__setattr__(
            self,
            '_has_key_norm',
            (not eff_key_cs)
            or (not self.strict_numeric_types)
            or (self.float_precision is not None)
            or (self.normalizer is not None),
        )
        if frozen_keys:
            canon_ignored = frozenset(self._canon_node(k, eff_key_cs, set(), {}) for k in frozen_keys)
            object.__setattr__(self, '_canonical_ignore_keys', canon_ignored)

    def replace(self, **changes: Any) -> 'Equivalence':
        """Return a new Equivalence with the specified fields replaced."""
        return dc_replace(self, **changes)

    def _normalize_float(self, value: float) -> tuple[Any, ...]:
        if math.isnan(value):
            return _CANON_NAN
        if math.isinf(value):
            return ('float', value)
        if self.float_precision is not None:
            value = round(value, self.float_precision)
        if value == 0.0:
            value = 0.0
        if not self.strict_numeric_types and value.is_integer():
            return ('int', int(value))
        return ('float', value)

    def _apply_normalizer(self, raw: Any, ancestors: set[int]) -> tuple[Any, bool]:
        if self.normalizer is None:
            return raw, False
        node = self.normalizer(raw)
        if node is not raw and _is_container(node):
            nid = id(node)
            if nid in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            ancestors.add(nid)
            return node, True
        return node, False

    def _canon_node(
        self,
        raw: Any,
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        raw_is_container = _is_container(raw)
        memo_key = (id(raw), active_cs)
        if raw_is_container:
            if memo_key[0] in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get(memo_key)
            if cached is not None:
                return cached
            ancestors.add(memo_key[0])

        added_norm_id: int | None = None
        try:
            node, added_norm = self._apply_normalizer(raw, ancestors)
            if added_norm:
                added_norm_id = id(node)
            result = self._canon_dispatch(node, active_cs, ancestors, memo)
        finally:
            if added_norm_id is not None:
                ancestors.discard(added_norm_id)
            if raw_is_container:
                ancestors.discard(memo_key[0])

        if raw_is_container:
            memo[memo_key] = result
        return result

    def _canon_mapping(
        self,
        node: Mapping[Any, Any],
        active_cs: bool,
        ancestors: set[int],
        memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> tuple[Any, ...]:
        seen_keys: set[tuple[Any, ...]] = set()
        entries: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
        for raw_k, raw_v in node.items():
            ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, memo)
            if ck in self._canonical_ignore_keys:
                continue
            cv = self._canon_node(raw_v, active_cs, ancestors, memo)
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
    ) -> tuple[Any, ...]:
        items = [self._canon_node(v, active_cs, ancestors, memo) for v in node]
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
        if isinstance(node, _AtomUnionBase):
            return ('atom_union', frozenset(self._canon_node(v, active_cs, ancestors, memo) for v in node))
        if _is_namedtuple(node):
            return ('namedtuple', _type_id(node), tuple(self._canon_node(v, active_cs, ancestors, memo) for v in node))
        if isinstance(node, (list, tuple)):
            return self._canon_sequence(node, active_cs, ancestors, memo)
        if isinstance(node, (set, frozenset)):
            inner = ('py_set', frozenset(self._canon_node(v, active_cs, ancestors, memo) for v in node))
            return ('typed', _type_id(node), inner) if self.strict_container_types else inner
        if isinstance(node, Mapping):
            return self._canon_mapping(node, active_cs, ancestors, memo)
        return _raise_unsupported(node)

    def canonicalize(self, value: Any) -> tuple[Any, ...]:
        """Return an exact, immutable, hashable canonical tuple with 0% collision risk."""
        return self._canon_node(value, self.case_sensitive, set(), {})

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
            out(_encode_str(node if active_cs else node.casefold()))
            return True
        if t in (bytes, bytearray):
            raw_b = bytes(node)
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
        out: Callable[[bytes], None],
    ) -> bool:
        """Write TLV frame via out(). Return False if an unordered element digest was emitted."""
        raw_is_container = _is_container(raw)
        memo_key = (id(raw), active_cs)
        if raw_is_container:
            if memo_key[0] in ancestors:
                raise ValueError('Circular reference detected during equivalence evaluation')
            cached = memo.get(memo_key)
            if cached is not None:
                out(_TAG_CONTAINER_DIGEST + cached)
                return False
            ancestors.add(memo_key[0])

        added_norm_id: int | None = None
        try:
            node, added_norm = self._apply_normalizer(raw, ancestors)
            if added_norm:
                added_norm_id = id(node)
            if self._write_scalar(node, active_cs, out):
                return True
            if not _is_container(node):
                _raise_unsupported(node)
            h = factory()
            self._write_container(node, active_cs, factory, ancestors, memo, canon_memo, h.update)
            digest = h.digest()
        finally:
            if added_norm_id is not None:
                ancestors.discard(added_norm_id)
            if raw_is_container:
                ancestors.discard(memo_key[0])

        if raw_is_container:
            memo[memo_key] = digest
        out(_TAG_CONTAINER_DIGEST + digest)
        return False

    def _write_type_prefix(self, node: Any, write: Callable[[bytes], None]) -> None:
        if self.strict_container_types:
            mod, qual = _type_id(node)
            write(_TAG_TYPED_CONTAINER + _encode_str(mod) + _encode_str(qual))

    def _write_sequence(
        self,
        node: list[Any] | tuple[Any, ...],
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        write: Callable[[bytes], None],
    ) -> None:
        self._write_type_prefix(node, write)
        if self.sequence_mode is SequenceMode.ORDERED:
            write(_TAG_SEQ + _PACK_U64(len(node)))
            for v in node:
                self._hash_scalar_or_container(v, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        child_digests = [self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node]
        if self.sequence_mode is SequenceMode.SET:
            child_digests = sorted(set(child_digests))
            tag = _TAG_SET
        else:
            child_digests.sort()
            tag = _TAG_MULTISET
        write(tag + _PACK_U64(len(child_digests)))
        for d in child_digests:
            write(d)

    def _write_mapping(
        self,
        node: Mapping[Any, Any],
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        write: Callable[[bytes], None],
    ) -> None:
        self._write_type_prefix(node, write)
        seen_exact: set[bytes] = set()
        seen_canon: set[tuple[Any, ...]] = set()
        entries: list[tuple[bytes, bytes | None, Any]] = []
        for raw_k, raw_v in node.items():
            k_buf = bytearray()
            exact = self._hash_scalar_or_container(
                raw_k, self._effective_key_case_sensitive, factory, ancestors, memo, canon_memo, k_buf.extend
            )
            k_bytes = bytes(k_buf)
            ck: tuple[Any, ...] | None = None
            if self._canonical_ignore_keys:
                ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, canon_memo)
                if ck in self._canonical_ignore_keys:
                    continue
            v_bytes: bytes | None = None
            if self.ignore_none_values:
                v_buf = bytearray()
                self._hash_scalar_or_container(raw_v, active_cs, factory, ancestors, memo, canon_memo, v_buf.extend)
                if v_buf == _TAG_NONE:
                    continue
                v_bytes = bytes(v_buf)
            self._record_unique_key(raw_k, k_bytes, exact, ck, ancestors, canon_memo, seen_exact, seen_canon)
            entries.append((k_bytes, v_bytes, raw_v))
        if self.ordered_mappings:
            write(_TAG_ODICT + _PACK_U64(len(entries)))
        else:
            entries.sort(key=lambda e: e[0])
            write(_TAG_DICT + _PACK_U64(len(entries)))
        for k_bytes, v_bytes, raw_v in entries:
            write(_TAG_ENTRY + k_bytes)
            if v_bytes is not None:
                write(v_bytes)
            else:
                self._hash_scalar_or_container(raw_v, active_cs, factory, ancestors, memo, canon_memo, write)

    def _record_unique_key(
        self,
        raw_k: Any,
        k_bytes: bytes,
        exact: bool,
        ck: tuple[Any, ...] | None,
        ancestors: set[int],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        seen_exact: set[bytes],
        seen_canon: set[tuple[Any, ...]],
    ) -> None:
        if exact:
            if k_bytes in seen_exact:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen_exact.add(k_bytes)
            return
        resolved_ck = (
            self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, canon_memo) if ck is None else ck
        )
        if resolved_ck in seen_canon:
            raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
        seen_canon.add(resolved_ck)

    def _write_container(
        self,
        node: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
        write: Callable[[bytes], None],
    ) -> None:
        if isinstance(node, _AtomUnionBase):
            digests = sorted({self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node})
            write(_TAG_ATOM_UNION + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if _is_namedtuple(node):
            mod, qual = _type_id(node)
            write(_TAG_NAMED_TUPLE + _encode_str(mod) + _encode_str(qual) + _PACK_U64(len(node)))
            for v in node:
                self._hash_scalar_or_container(v, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        if isinstance(node, (list, tuple)):
            self._write_sequence(node, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        if isinstance(node, (set, frozenset)):
            self._write_type_prefix(node, write)
            digests = sorted({self._child_digest(v, active_cs, factory, ancestors, memo, canon_memo) for v in node})
            write(_TAG_PY_SET + _PACK_U64(len(digests)))
            for d in digests:
                write(d)
            return
        if isinstance(node, Mapping):
            self._write_mapping(node, active_cs, factory, ancestors, memo, canon_memo, write)
            return
        _raise_unsupported(node)

    def _child_digest(
        self,
        raw: Any,
        active_cs: bool,
        factory: HasherFactory,
        ancestors: set[int],
        memo: dict[tuple[int, bool], bytes],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bytes:
        h = factory()
        self._hash_scalar_or_container(raw, active_cs, factory, ancestors, memo, canon_memo, h.update)
        return h.digest()

    def fingerprint(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> bytes:
        """Return a deterministic, versioned streaming TLV digest.

        Args:
            value: Atom to fingerprint.
            digest_size: BLAKE2b digest length in bytes (1..64, default 32).
                Mutually exclusive with `hasher`.
            hasher: Optional zero-argument factory returning a Hasher instance.

        Returns:
            Binary digest bytes.
        """
        factory = self._resolve_hasher_factory(digest_size, hasher)
        h = factory()
        self._hash_scalar_or_container(value, self.case_sensitive, factory, set(), {}, {}, h.update)
        return h.digest()

    def fingerprint_hex(
        self,
        value: Any,
        *,
        digest_size: int | None = None,
        hasher: HasherFactory | None = None,
    ) -> str:
        """Return `fingerprint()` encoded as a lowercase hexadecimal string."""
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
    ) -> bool:
        l_is_c = _is_container(raw_l)
        r_is_c = _is_container(raw_r)
        if l_is_c and id(raw_l) in anc_l:
            raise ValueError('Circular reference detected during equivalence evaluation')
        if r_is_c and id(raw_r) in anc_r:
            raise ValueError('Circular reference detected during equivalence evaluation')
        mkey = (id(raw_l), id(raw_r), active_cs)
        if l_is_c and r_is_c:
            cached = eq_memo.get(mkey)
            if cached is not None:
                return cached
        if l_is_c:
            anc_l.add(id(raw_l))
        if r_is_c:
            anc_r.add(id(raw_r))
        nl_id: int | None = None
        nr_id: int | None = None
        try:
            left, added_l = self._apply_normalizer(raw_l, anc_l)
            if added_l:
                nl_id = id(left)
            right, added_r = self._apply_normalizer(raw_r, anc_r)
            if added_r:
                nr_id = id(right)
            res = self._eq_dispatch(left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo)
        finally:
            if nl_id is not None:
                anc_l.discard(nl_id)
            if nr_id is not None:
                anc_r.discard(nr_id)
            if l_is_c:
                anc_l.discard(id(raw_l))
            if r_is_c:
                anc_r.discard(id(raw_r))
        if l_is_c and r_is_c:
            eq_memo[mkey] = res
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
    ) -> bool:
        if self.strict_container_types and type(left) is not type(right):
            return False
        if self.sequence_mode is SequenceMode.ORDERED:
            return len(left) == len(right) and all(
                self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                for a, b in zip(left, right, strict=True)
            )
        if self.sequence_mode is SequenceMode.MULTISET:
            if len(left) != len(right):
                return False
            cl = Counter(self._canon_node(v, active_cs, anc_l, canon_memo) for v in left)
            cr = Counter(self._canon_node(v, active_cs, anc_r, canon_memo) for v in right)
            return cl == cr
        sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
        sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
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
    ) -> bool:
        if self.strict_container_types and type(left) is not type(right):
            return False
        if (
            not self.ordered_mappings
            and not self._has_mapping_filter
            and not self._has_key_norm
            and all(type(k) is str for k in left)
            and all(type(k) is str for k in right)
        ):
            if len(left) != len(right):
                return False
            for k, lv in left.items():
                rv = right.get(k, _ABSENT)
                if rv is _ABSENT or not self._eq_nodes(lv, rv, active_cs, anc_l, anc_r, eq_memo, canon_memo):
                    return False
            return True
        ml = self._prepare_mapping(left, active_cs, anc_l, canon_memo)
        mr = self._prepare_mapping(right, active_cs, anc_r, canon_memo)
        if len(ml) != len(mr):
            return False
        if self.ordered_mappings:
            return all(
                kl == kr and self._eq_nodes(vl, vr, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                for (kl, vl), (kr, vr) in zip(ml, mr, strict=True)
            )
        dl, dr = dict(ml), dict(mr)
        if dl.keys() != dr.keys():
            return False
        return all(
            self._eq_nodes(vl, dr[k], active_cs, anc_l, anc_r, eq_memo, canon_memo) for k, vl in dl.items()
        )

    def _eq_dispatch_containers(
        self,
        left: Any,
        right: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bool:
        if isinstance(left, _AtomUnionBase) or isinstance(right, _AtomUnionBase):
            if not (isinstance(left, _AtomUnionBase) and isinstance(right, _AtomUnionBase)):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
            return sl == sr
        l_nt, r_nt = _is_namedtuple(left), _is_namedtuple(right)
        if l_nt or r_nt:
            if not (l_nt and r_nt and _type_id(left) == _type_id(right) and len(left) == len(right)):
                return False
            return all(
                self._eq_nodes(a, b, active_cs, anc_l, anc_r, eq_memo, canon_memo)
                for a, b in zip(left, right, strict=True)
            )
        if isinstance(left, (list, tuple)) or isinstance(right, (list, tuple)):
            if not (isinstance(left, (list, tuple)) and isinstance(right, (list, tuple))):
                return False
            return self._eq_sequences(left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo)
        if isinstance(left, (set, frozenset)) or isinstance(right, (set, frozenset)):
            if not (isinstance(left, (set, frozenset)) and isinstance(right, (set, frozenset))):
                return False
            if self.strict_container_types and type(left) is not type(right):
                return False
            sl = {self._canon_node(v, active_cs, anc_l, canon_memo) for v in left}
            sr = {self._canon_node(v, active_cs, anc_r, canon_memo) for v in right}
            return sl == sr
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            return self._eq_mappings(left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo)
        return False

    def _eq_dispatch(
        self,
        left: Any,
        right: Any,
        active_cs: bool,
        anc_l: set[int],
        anc_r: set[int],
        eq_memo: dict[tuple[int, int, bool], bool],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> bool:
        if not _is_supported_value(left):
            _raise_unsupported(left)
        if not _is_supported_value(right):
            _raise_unsupported(right)
        if left is None or right is None:
            return left is None and right is None
        if left is MISSING or right is MISSING:
            return left is MISSING and right is MISSING
        tl, tr = type(left), type(right)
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
        return self._eq_dispatch_containers(left, right, active_cs, anc_l, anc_r, eq_memo, canon_memo)

    def _prepare_mapping(
        self,
        mapping: Mapping[Any, Any],
        active_cs: bool,
        ancestors: set[int],
        canon_memo: dict[tuple[int, bool], tuple[Any, ...]],
    ) -> list[tuple[tuple[Any, ...], Any]]:
        seen: set[tuple[Any, ...]] = set()
        out: list[tuple[tuple[Any, ...], Any]] = []
        for raw_k, raw_v in mapping.items():
            ck = self._canon_node(raw_k, self._effective_key_case_sensitive, ancestors, canon_memo)
            if ck in self._canonical_ignore_keys:
                continue
            if self.ignore_none_values:
                if _is_container(raw_v) and id(raw_v) in ancestors:
                    raise ValueError('Circular reference detected during equivalence evaluation')
                norm_v, added = self._apply_normalizer(raw_v, ancestors)
                if added:
                    ancestors.discard(id(norm_v))
                if norm_v is None:
                    continue
            if ck in seen:
                raise ValueError(f"Duplicate normalized mapping key: {_format_atom(raw_k)}")
            seen.add(ck)
            out.append((ck, raw_v))
        return out

    def equal(self, left: Any, right: Any) -> bool:
        """Short-circuiting structural equality with 0% collision risk."""
        return self._eq_nodes(left, right, self.case_sensitive, set(), set(), {}, {})


_patch_frozen_slots(Equivalence)
Equivalence.STRICT = Equivalence()
Equivalence.JSON = Equivalence(strict_numeric_types=False, strict_container_types=False)
