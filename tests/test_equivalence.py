import ast
import gc
import hashlib
import math
import time
import weakref
from collections import ChainMap, Counter, OrderedDict, UserDict, defaultdict
from collections.abc import Mapping
from dataclasses import FrozenInstanceError, asdict, dataclass
from decimal import Decimal
from enum import IntEnum, StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

import pytest

import mappingtools
from mappingtools.collectors import AutoMapper
from mappingtools.equivalence import FORMAT_VERSION, Equivalence, SequenceMode, _format_atom
from mappingtools.resolvers import AtomUnion, Resolver
from mappingtools.typing import MISSING


class Point(NamedTuple):
    x: int
    y: int


class ColorInt(IntEnum):
    RED = 1


class ColorStr(StrEnum):
    RED = 'red'


@dataclass
class Order:
    order_id: int
    tags: list[str]


@dataclass
class Box:
    value: Any


@dataclass(frozen=True)
class KeyBox:
    val: int


class _NonBoolEqNormalizer:
    def __eq__(self, other: object) -> Any:
        raise ValueError('ambiguous truth value')

    def __call__(self, value: Any) -> Any:
        return value


class EphemeralItemMapping(Mapping[str, Any]):
    def __init__(self, k: int) -> None:
        self._k = k

    def __getitem__(self, key: str) -> Any:
        if key == 'nested':
            return {'items': [self._k]}
        raise KeyError(key)

    def __iter__(self):
        yield 'nested'

    def __len__(self) -> int:
        return 1


class CaseInsensitiveMapping(Mapping[str, Any]):
    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data
        self._lower = {k.lower(): v for k, v in data.items()}

    def __getitem__(self, key: str) -> Any:
        return self._lower[key.lower()]

    def __iter__(self):
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


class DuplicateKeyMapping(Mapping[str, Any]):
    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        self._pairs = pairs

    def __getitem__(self, key: str) -> Any:
        for k, v in self._pairs:
            if k == key:
                return v
        raise KeyError(key)

    def __iter__(self):
        for k, _ in self._pairs:
            yield k

    def __len__(self) -> int:
        return len(self._pairs)


def _assert_oracle(eq: Equivalence, left, right, expected: bool) -> None:
    assert eq.equal(left, right) is expected
    assert eq.equal(right, left) is expected
    assert (eq.canonicalize(left) == eq.canonicalize(right)) is expected
    assert (eq.fingerprint(left) == eq.fingerprint(right)) is expected
    assert eq.fingerprint_hex(left) == eq.fingerprint(left).hex()
    assert eq.fingerprint_hex(right) == eq.fingerprint(right).hex()


def test_format_version_constant_and_top_level_export():
    # Arrange / Act / Assert
    assert FORMAT_VERSION == 1
    assert 'equivalence' in mappingtools.__all__
    assert mappingtools.equivalence.Equivalence is Equivalence

    # Verify equivalence.py and resolvers.py do not import mappingtools.traversal
    src_root = Path(__file__).resolve().parents[1] / 'src' / 'mappingtools'
    for rel in ('equivalence.py', 'resolvers.py'):
        tree = ast.parse((src_root / rel).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith('mappingtools.traversal'), f"{rel} imports {node.module}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith('mappingtools.traversal'), f"{rel} imports {alias.name}"


@pytest.mark.parametrize(
    ('eq', 'left', 'right', 'expected'),
    [
        (Equivalence.STRICT, True, 1, False),
        (Equivalence.STRICT, False, 0, False),
        (Equivalence.STRICT, True, 1.0, False),
        (Equivalence.STRICT, 1, 1.0, False),
        (Equivalence.JSON, True, 1, False),
        (Equivalence.JSON, False, 0, False),
        (Equivalence.JSON, 1, 1.0, True),
        (Equivalence.JSON, 0, -0.0, True),
        (Equivalence.STRICT, -0.0, 0.0, True),
        (Equivalence.STRICT, float('nan'), float('-nan'), True),
        (Equivalence.STRICT, float('inf'), float('-inf'), False),
        (Equivalence.STRICT, float('inf'), float('inf'), True),
        (Equivalence.STRICT, 2**53, 2**53 + 1, False),
        (Equivalence.JSON, 2**53, 2**53 + 1, False),
        pytest.param(Equivalence.STRICT, 10**5000, 10**5000, True, id='huge-int-pos-eq'),
        pytest.param(Equivalence.STRICT, -10**5000, -10**5000, True, id='huge-int-neg-eq'),
        pytest.param(Equivalence.STRICT, -10**5000, 10**5000, False, id='huge-int-sign-neq'),
        (Equivalence.STRICT, 0, 0, True),
        (Equivalence.STRICT, -1, -128, False),
        (Equivalence.STRICT, -128, -129, False),
        (Equivalence.STRICT, 127, 128, False),
        (Equivalence.STRICT, b'abc', bytearray(b'abc'), True),
        (Equivalence.STRICT, b'abc', 'abc', False),
        (Equivalence.STRICT, {1, 2}, frozenset({1, 2}), False),
        (Equivalence.JSON, {1, 2}, frozenset({1, 2}), True),
        (Equivalence.STRICT, frozenset({True}), frozenset({1}), False),
        (Equivalence.STRICT, {float('nan'), float('-nan')}, {float('nan')}, True),
        (Equivalence.STRICT, [1, 2], (1, 2), False),
        (Equivalence.JSON, [1, 2], (1, 2), True),
        (Equivalence.STRICT, {'a': 1}, OrderedDict([('a', 1)]), False),
        (Equivalence.JSON, {'a': 1}, OrderedDict([('a', 1)]), True),
        (Equivalence.JSON, Point(1, 2), [1, 2], False),
        (Equivalence.JSON, Point(1, 2), (1, 2), False),
        (Equivalence.STRICT, Point(1, 2), Point(1, 2), True),
        (Equivalence(sequence_mode=SequenceMode.SET), Point(1, 2), Point(2, 1), False),
        (Equivalence(sequence_mode=SequenceMode.MULTISET), Point(1, 2), Point(2, 1), False),
        (Equivalence.STRICT, MISSING, MISSING, True),
        (Equivalence.STRICT, MISSING, None, False),
        (Equivalence.STRICT, AtomUnion([1, 2]), AtomUnion([2, 1]), True),
        (Equivalence.JSON, AtomUnion([1, 2]), (1, 2), False),
        (Equivalence.JSON, AtomUnion([1, 2]), [1, 2], False),
        (Equivalence.STRICT, '\ud800', '\ud800', True),
        (Equivalence.STRICT, '\ud800', '\ud801', False),
        (Equivalence.STRICT, '\ud800\udc00', '\U00010000', False),
        (
            Equivalence(sequence_mode=SequenceMode.MULTISET),
            ['a', 'b', 'a'],
            ['b', 'a', 'a'],
            True,
        ),
        (
            Equivalence(sequence_mode=SequenceMode.MULTISET),
            ['a', 'b', 'a'],
            ['b', 'a'],
            False,
        ),
        (
            Equivalence(sequence_mode=SequenceMode.SET),
            ['a', 'b', 'a'],
            ['b', 'a'],
            True,
        ),
        (
            Equivalence(ordered_mappings=True),
            {'a': 1, 'b': 2},
            {'b': 2, 'a': 1},
            False,
        ),
        (
            Equivalence(ordered_mappings=False),
            {'a': 1, 'b': 2},
            {'b': 2, 'a': 1},
            True,
        ),
        (
            Equivalence(case_sensitive=False),
            b'AbC',
            b'abc',
            False,
        ),
        (
            Equivalence(case_sensitive=False),
            {'K': 'Hello'},
            {'k': 'hello'},
            True,
        ),
        (
            Equivalence(case_sensitive=False, key_case_sensitive=True),
            {'K': 'Hello'},
            {'k': 'hello'},
            False,
        ),
        (
            Equivalence(key_case_sensitive=False),
            {('A', 1): 'x'},
            {('a', 1): 'x'},
            True,
        ),
        (
            Equivalence.STRICT,
            {None: 1, MISSING: 2, (1, 'a'): 3, frozenset({4}): 5, b'k': 6, float('nan'): 7},
            {float('-nan'): 7, b'k': 6, frozenset({4}): 5, (1, 'a'): 3, MISSING: 2, None: 1},
            True,
        ),
        (
            Equivalence(float_precision=2),
            -0.0001,
            0.0001,
            True,
        ),
        (
            Equivalence(float_precision=2, strict_numeric_types=False),
            1.001,
            1,
            True,
        ),
        (
            Equivalence(float_precision=0),
            2.5,
            2.0,
            True,
        ),
        (
            Equivalence(float_precision=0),
            3.5,
            4.0,
            True,
        ),
        (
            Equivalence(float_precision=2),
            2.675,
            round(2.675, 2),
            True,
        ),
    ],
)
def test_oracle_invariant(eq, left, right, expected):
    # Arrange / Act / Assert
    _assert_oracle(eq, left, right, expected)


def test_equivalence_kw_only_replace_hashable_repr_and_validation():
    # Arrange
    eq = Equivalence.JSON.replace(case_sensitive=False, ignore_keys=['id'])
    huge_ignored = Equivalence(ignore_keys=list(range(500)))

    # Act / Assert
    assert eq.case_sensitive is False
    assert eq.strict_numeric_types is False
    assert isinstance(hash(eq), int)
    assert repr(Equivalence.STRICT) == 'Equivalence.STRICT'
    assert repr(Equivalence.JSON) == 'Equivalence.JSON'
    assert 'ignore_keys=' in repr(eq)
    assert '...' in repr(huge_ignored)
    assert len(repr(huge_ignored)) < 120

    with pytest.raises(FrozenInstanceError):
        Equivalence.STRICT.extra = 1  # type: ignore[attr-defined]
    with pytest.raises(FrozenInstanceError):
        del Equivalence.STRICT.extra  # type: ignore[attr-defined]

    with pytest.raises(TypeError):
        Equivalence(SequenceMode.SET)  # type: ignore[misc]
    with pytest.raises(TypeError, match='sequence_mode'):
        Equivalence(sequence_mode='set')  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='ordered_mappings'):
        Equivalence(ordered_mappings=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='key_case_sensitive'):
        Equivalence(key_case_sensitive='no')  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='not bool'):
        Equivalence(float_precision=True)
    with pytest.raises(ValueError, match='>= 0'):
        Equivalence(float_precision=-1)
    with pytest.raises(TypeError, match='not str/bytes'):
        Equivalence(ignore_keys='id')
    with pytest.raises(TypeError, match='iterable'):
        Equivalence(ignore_keys=123)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='normalizer'):
        Equivalence(normalizer='bad')  # type: ignore[arg-type]


def test_ignore_keys_distinct_types_canonical_equality_and_replace():
    # Arrange
    eq_int = Equivalence(ignore_keys=[1])
    eq_bool = Equivalence(ignore_keys=[True])
    eq_float = Equivalence(ignore_keys=[1.0])
    eq_both = Equivalence(ignore_keys=[1, True, 1.0, 0, False, 0.0])
    eq_tuple = Equivalence(ignore_keys=[(True,), (1,)])
    eq_bytearray = Equivalence(ignore_keys=[bytearray(b'a')])
    eq_nan_1 = Equivalence(ignore_keys=[float('nan')])
    eq_nan_2 = Equivalence(ignore_keys=[float('-nan')])
    eq_ci_lower = Equivalence(ignore_keys=['a'], key_case_sensitive=False)
    eq_ci_upper = Equivalence(ignore_keys=['A'], key_case_sensitive=False)
    eq_replaced = eq_both.replace(case_sensitive=False)

    # Act / Assert
    assert eq_int != eq_bool
    assert eq_int != eq_float
    assert eq_bool != eq_float
    assert eq_nan_1 == eq_nan_2
    assert hash(eq_nan_1) == hash(eq_nan_2)
    assert eq_ci_lower == eq_ci_upper
    assert hash(eq_ci_lower) == hash(eq_ci_upper)

    _assert_oracle(eq_int, {1: 'drop'}, {}, True)
    _assert_oracle(eq_int, {True: 'keep'}, {}, False)
    _assert_oracle(eq_bool, {True: 'drop'}, {}, True)
    _assert_oracle(eq_bool, {1: 'keep'}, {}, False)
    for k in (1, True, 1.0, 0, False, 0.0):
        _assert_oracle(eq_both, {k: 'x'}, {}, True)
    for k in (1, True):
        _assert_oracle(eq_replaced, {k: 'x'}, {}, True)
    for k in ((True,), (1,)):
        _assert_oracle(eq_tuple, {k: 1}, {}, True)
    _assert_oracle(eq_bytearray, {b'a': 1}, {}, True)
    _assert_oracle(eq_nan_1, {float('nan'): 1}, {}, True)


def test_ignore_keys_ignore_none_and_duplicate_key_errors():
    # Arrange
    eq_ignore = Equivalence(ignore_keys={'Updated_At', 1}, key_case_sensitive=False)
    eq_none = Equivalence(ignore_none_values=True)
    eq_ci = Equivalence(key_case_sensitive=False)
    eq_ci_none = Equivalence(key_case_sensitive=False, ignore_none_values=True)

    # Act / Assert
    _assert_oracle(
        eq_ignore,
        {'updated_at': 't1', 1: 'drop'},
        {'UPDATED_AT': 't2'},
        True,
    )
    _assert_oracle(eq_ignore, {True: 'keep'}, {}, False)
    _assert_oracle(eq_ignore, {1.0: 'keep_f'}, {}, False)
    _assert_oracle(eq_ignore, {True: 'a'}, {1: 'a'}, False)
    _assert_oracle(eq_ignore, {1.0: 'a'}, {1: 'a'}, False)

    _assert_oracle(eq_none, {'a': 1, 'b': None}, {'a': 1}, True)
    _assert_oracle(eq_none, [1, None], [1], False)

    for fn in (eq_ci.canonicalize, eq_ci.fingerprint, lambda d: eq_ci.equal(d, {})):
        with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
            fn({'a': 1, 'A': 2})

    # Colliding key dropped by ignore_none_values does not collide
    _assert_oracle(eq_ci_none, {'a': 1, 'A': None}, {'a': 1}, True)

    # OrderedDict (>16-byte qualname/module) under strict_container_types=True succeeds
    od = OrderedDict([('a', 1)])
    assert len(f"{type(od).__module__}.{type(od).__qualname__}") > 16
    assert len(Equivalence.STRICT.fingerprint(od)) == 32

    # defaultdict stays unmutated during equal()
    dd = defaultdict(list, {'a': [1]})
    assert Equivalence.STRICT.equal(dd, {'b': [2]}) is False
    assert 'b' not in dd


def test_memo_id_reuse_prevented_for_normalizer_and_ephemeral_mappings():
    # Arrange
    eq_order = Equivalence(normalizer=lambda v: asdict(v) if isinstance(v, Order) else v)
    left = [Order(1, ['a']), Order(2, ['b'])]
    right = [Order(1, ['a']), Order(2, ['a'])]

    ephemeral_left = [EphemeralItemMapping(1), EphemeralItemMapping(2)]
    ephemeral_right = [EphemeralItemMapping(1), EphemeralItemMapping(1)]

    # Act / Assert
    _assert_oracle(eq_order, left, right, False)
    _assert_oracle(Equivalence.JSON, ephemeral_left, ephemeral_right, False)


def test_projected_custom_object_cycle_and_dag():
    # Arrange
    eq_box = Equivalence(normalizer=lambda v: {'value': v.value} if isinstance(v, Box) else v)

    cyclic = Box(None)
    cyclic.value = cyclic

    dag = Box([1, 2])
    for _ in range(40):
        dag = Box((dag, dag))

    # Act / Assert
    with pytest.raises(ValueError, match='Circular reference'):
        eq_box.canonicalize(cyclic)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_box.fingerprint(cyclic)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_box.equal(cyclic, cyclic)

    start = time.perf_counter()
    digest = eq_box.fingerprint(dag)
    elapsed = time.perf_counter() - start
    assert len(digest) == 32
    assert elapsed < 1.0


def test_mapping_subclasses_automapper_custom_and_factory_local_types():
    # Arrange
    cm = ChainMap({'a': 1}, {'b': 2})
    mp = MappingProxyType({'a': 1, 'b': 2})
    ud = UserDict({'a': 1, 'b': 2})
    cnt = Counter({'a': 1, 'b': 2})
    for m in (cm, mp, ud, cnt):
        _assert_oracle(Equivalence.JSON, m, {'a': 1, 'b': 2}, True)

    # AutoMapper must not be mutated by equal() (populated via key access, not dict alphabet)
    am = AutoMapper()
    _ = am['b']
    before_keys = list(am.keys())
    assert len(am) == 1
    assert Equivalence.JSON.equal(am, {'a': 'B'}) is False
    assert list(am.keys()) == before_keys

    # CaseInsensitiveMapping obeys Oracle Invariant and symmetry
    ci_map = CaseInsensitiveMapping({'A': 1})
    _assert_oracle(Equivalence.JSON, {'a': 1}, ci_map, False)
    _assert_oracle(Equivalence.STRICT, CaseInsensitiveMapping({'a': 1}), CaseInsensitiveMapping({'A': 1}), False)

    # DuplicateKeyMapping raises ValueError consistently across all 3 methods
    dup = DuplicateKeyMapping([('a', 1), ('a', 2)])
    for fn in (
        Equivalence.STRICT.canonicalize,
        Equivalence.STRICT.fingerprint,
        lambda d: Equivalence.STRICT.equal(d, d),
    ):
        with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
            fn(dup)

    # StrEnum key inside dict fails closed in equal()
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence.STRICT.equal({'a': 1}, {ColorStr.RED: 1})

    # Factory-local subclasses sharing (__module__, __qualname__) obey Oracle Invariant
    def make_subclasses():
        class LocalDict(dict):
            pass

        class LocalList(list):
            pass

        class LocalSet(set):
            pass

        return LocalDict, LocalList, LocalSet

    d1, l1, s1 = make_subclasses()
    d2, l2, s2 = make_subclasses()
    _assert_oracle(Equivalence.STRICT, d1({'a': 1}), d2({'a': 1}), True)
    _assert_oracle(Equivalence.STRICT, l1([1, 2]), l2([1, 2]), True)
    _assert_oracle(Equivalence.STRICT, s1({1, 2}), s2({1, 2}), True)


def test_eq_mappings_unequal_length_non_str_keys_and_mutable_ignore_keys():
    # Arrange / Act / Assert — unequal-length dicts with non-str keys still validate
    for eq, left, right in (
        (Equivalence.STRICT, {float('nan'): 1, float('-nan'): 2}, {}),
        (Equivalence(float_precision=0), {1.1: 1, 1.2: 2}, {}),
        (Equivalence(sequence_mode=SequenceMode.SET), {(1, 2): 1, (2, 1): 2}, {}),
    ):
        with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
            eq.equal(left, right)
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence.STRICT.equal({'a': 1, 'b': 2}, {ColorStr.RED: 1})

    # Mutable containers inside ignore_keys are snapshotted at construction
    ba = bytearray(b'secret')
    nested = [bytearray(b'inner')]
    eq_ba = Equivalence(ignore_keys=[ba, ('wrap', nested)])
    ba[:] = b'public'
    nested[0][:] = b'tamper'
    nested.append(bytearray(b'extra'))
    assert eq_ba.equal({b'secret': 1}, {}) is True
    assert eq_ba.replace(case_sensitive=False).equal({b'secret': 1}, {}) is True
    assert "b'secret'" in repr(eq_ba)
    assert 'tamper' not in repr(eq_ba)

    # Custom normalizer with non-bool __eq__ must not crash Equivalence.__repr__
    eq_nb = Equivalence(normalizer=_NonBoolEqNormalizer())
    assert 'normalizer=' in repr(eq_nb)


def test_normalizer_single_shot_counts_and_key_collision():
    # Arrange
    calls: list[Any] = []

    def track(value):
        calls.append(value)
        if value == 'DROP':
            return None
        return ('KeyBox', value.val) if isinstance(value, KeyBox) else value

    eq_drop = Equivalence(ignore_none_values=True, normalizer=track)
    eq_ik = Equivalence(ignore_keys=['ignored'], normalizer=track)
    eq_n = Equivalence(normalizer=track)
    eq_key_collide = Equivalence(normalizer=lambda v: 'k' if v in ('a', 'b') else v)

    # Act / Assert — single-shot check under ignore_none_values=True
    calls.clear()
    assert eq_drop.equal({'x': 1, 'y': 'DROP'}, {'x': 1, 'y': 'DROP'}) is True
    assert calls.count(1) == 2
    assert calls.count('DROP') == 2

    sub = {'z': 99}
    calls.clear()
    assert len(eq_drop.fingerprint({'a': sub, 'b': sub})) == 32
    assert sum(1 for x in calls if x is sub) == 1
    calls.clear()
    assert eq_drop.equal({'a': sub, 'b': sub}, {'a': sub, 'b': sub}) is True
    assert sum(1 for x in calls if x is sub) == 2

    calls.clear()
    assert eq_drop.canonicalize({'x': 1, 'y': 'DROP'}) == (
        'typed',
        ('builtins', 'dict'),
        ('dict', frozenset({(('str', 'x'), ('int', 1))})),
    )
    assert calls.count(1) == 1
    assert calls.count('DROP') == 1

    calls.clear()
    assert len(eq_drop.fingerprint({'x': 1, 'y': 'DROP'})) == 32
    assert calls.count(1) == 1
    assert calls.count('DROP') == 1

    # Single-shot check for container mapping-key children under ignore_keys and digest collisions
    calls.clear()
    eq_ik.fingerprint({(1, 2): 'v'})
    assert calls.count(1) == 1
    assert calls.count(2) == 1
    calls.clear()
    eq_ik.fingerprint({KeyBox(42): 'v'})
    assert calls.count('KeyBox') == 1
    assert calls.count(42) == 1
    calls.clear()
    eq_n.fingerprint({frozenset({i}): f"v{i}" for i in range(20)}, digest_size=1)
    assert all(calls.count(i) == 1 for i in range(20))

    # Normalizer-induced mapping key collision raises ValueError
    for fn in (eq_key_collide.canonicalize, eq_key_collide.fingerprint, lambda d: eq_key_collide.equal(d, {})):
        with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
            fn({'a': 1, 'b': 2})


def test_diamond_dag_performance_and_parity():
    # Arrange
    shared: list = [1, 2]
    for _ in range(50):
        shared = [shared, shared]

    # Small unrolled parity check
    leaf_a = {'k': [1, 2]}
    dag = [leaf_a, leaf_a]
    unrolled = [{'k': [1, 2]}, {'k': [1, 2]}]

    # Act
    start = time.perf_counter()
    dag_fp = Equivalence.STRICT.fingerprint(shared)
    elapsed = time.perf_counter() - start

    # Assert
    assert len(dag_fp) == 32
    assert elapsed < 1.0
    assert Equivalence.STRICT.fingerprint(dag) == Equivalence.STRICT.fingerprint(unrolled)
    assert Equivalence.STRICT.equal(dag, unrolled) is True


def test_cycle_detection_including_normalizer_masking():
    # Arrange
    cyclic_list: list = []
    cyclic_list.append(cyclic_list)
    cyclic_dict: dict = {}
    cyclic_dict['self'] = cyclic_dict
    call_count = 0

    def mask_on_nested_value(value):
        nonlocal call_count
        call_count += 1
        return None if call_count >= 3 else value

    eq_mask = Equivalence(ignore_none_values=True, normalizer=mask_on_nested_value)

    # Act / Assert
    for eq, obj in (
        (Equivalence.STRICT, cyclic_list),
        (Equivalence.STRICT, cyclic_dict),
    ):
        with pytest.raises(ValueError, match='Circular reference'):
            eq.canonicalize(obj)
        with pytest.raises(ValueError, match='Circular reference'):
            eq.fingerprint(obj)
        with pytest.raises(ValueError, match='Circular reference'):
            eq.equal(obj, obj)

    # Even when normalizer would return None on the nested cyclic value, _prepare_mapping catches the cycle first
    with pytest.raises(ValueError, match='Circular reference'):
        eq_mask.equal(cyclic_dict, {'self': 1})
    call_count = 0
    with pytest.raises(ValueError, match='Circular reference'):
        eq_mask.canonicalize(cyclic_dict)
    call_count = 0
    with pytest.raises(ValueError, match='Circular reference'):
        eq_mask.fingerprint(cyclic_dict)


@pytest.mark.parametrize('unsupported', [Decimal('1.0'), ColorInt.RED, ColorStr.RED, object()])
def test_unsupported_types_fail_closed_across_all_methods(unsupported):
    # Arrange
    eq = Equivalence.STRICT

    # Act / Assert
    with pytest.raises(TypeError, match='Unsupported type'):
        eq.canonicalize(unsupported)
    with pytest.raises(TypeError, match='Unsupported type'):
        eq.fingerprint(unsupported)
    with pytest.raises(TypeError, match='Unsupported type'):
        eq.fingerprint_hex(unsupported)
    for valid in (1, None, 'a', {'k': 1}):
        with pytest.raises(TypeError, match='Unsupported type'):
            eq.equal(valid, unsupported)
        with pytest.raises(TypeError, match='Unsupported type'):
            eq.equal(unsupported, valid)


def test_digest_options_and_custom_hasher_factory():
    # Arrange
    eq = Equivalence.JSON
    payload = {'a': 1, 'b': [2, 3]}

    class BadHasher:
        def update(self, data: bytes, /) -> None:
            pass

        def digest(self) -> str:  # type: ignore[override]
            return 'not-bytes'

    # Act
    fp_16 = eq.fingerprint(payload, digest_size=16)
    fp_sha256 = eq.fingerprint(payload, hasher=hashlib.sha256)
    hex_sha256 = eq.fingerprint_hex(payload, hasher=hashlib.sha256)

    # Assert
    assert len(fp_16) == 16
    assert len(fp_sha256) == 32
    assert hex_sha256 == fp_sha256.hex()
    assert fp_sha256 != eq.fingerprint(payload)

    with pytest.raises(TypeError, match='must return bytes'):
        eq.fingerprint(payload, hasher=BadHasher)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='together'):
        eq.fingerprint(payload, digest_size=16, hasher=hashlib.sha256)
    with pytest.raises(TypeError, match='callable'):
        eq.fingerprint(payload, hasher='sha256')  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='not bool'):
        eq.fingerprint(payload, digest_size=True)
    with pytest.raises(ValueError, match='between 1 and 64'):
        eq.fingerprint(payload, digest_size=0)
    with pytest.raises(ValueError, match='between 1 and 64'):
        eq.fingerprint(payload, digest_size=65)


def test_tiny_digest_size_duplicate_key_check_and_order_invariance():
    # Arrange — digest_size=1 forces container-key digest collisions
    eq = Equivalence(sequence_mode=SequenceMode.SET)
    mapping = {frozenset({i}): f"val-{i}" for i in range(20)}
    reversed_mapping = dict(reversed(list(mapping.items())))

    # Act
    digest_fwd = eq.fingerprint(mapping, digest_size=1)
    digest_rev = eq.fingerprint(reversed_mapping, digest_size=1)

    # Assert
    assert len(digest_fwd) == 1
    assert digest_fwd == digest_rev
    with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
        eq.fingerprint({(1, 2): 'a', (2, 1): 'b'}, digest_size=1)


def test_type_prefix_cache_does_not_retain_dynamic_classes_and_bounded_atom_union_repr():
    # Arrange
    def make_dynamic_type():
        class DynDict(dict):
            payload = bytearray(1024 * 64)

        Equivalence.STRICT.fingerprint(DynDict({'a': 1}))
        return weakref.ref(DynDict)

    ref = make_dynamic_type()
    gc.collect()
    assert ref() is None

    # Nested AtomUnion DAG repr must stay bounded in O(1)
    nested = AtomUnion([0])
    for _ in range(20):
        nested = AtomUnion([(0, nested), (1, nested)])
    start = time.perf_counter()
    rendered = repr(nested)
    formatted = _format_atom(nested)
    elapsed = time.perf_counter() - start
    assert '...' in rendered
    assert rendered == formatted
    assert elapsed < 0.25


def test_bounded_error_formatting_for_container_subclass_dags():
    # Arrange
    eq = Equivalence.STRICT
    shared: Any = OrderedDict([('k', 1)])
    for _ in range(18):
        shared = OrderedDict([('a', shared), ('b', shared)])
    dd = defaultdict(list, {'a': shared})
    nt = Point(shared, shared)  # type: ignore[arg-type]

    # Act / Assert
    for container in (shared, dd, nt):
        start = time.perf_counter()
        with pytest.raises(ValueError, match='Strict conflict'):
            Resolver.strict(eq)(container, {'other': 1})
        assert time.perf_counter() - start < 0.25


@pytest.mark.parametrize(
    ('eq', 'value', 'expected_hex'),
    [
        (Equivalence.STRICT, None, '99552de50adc536f9566a6f5e567223ba9a1fedf1cdac7beddd5d10840339773'),
        (Equivalence.STRICT, False, '8c02479eed5536e72a4462ac4340e33510f3cdabeb4f991274d812f47fcb8daf'),
        (Equivalence.STRICT, True, '95eb965981cf16e0950bcb5c56c33573e7d166f2e4cf27391936e19759b36209'),
        (Equivalence.STRICT, 0, '40d05f857a7f70c80d5a123610c38f329f6c736b13e99db590a982077c1f3c40'),
        (Equivalence.STRICT, -1, '8441a6380afe2c130d7f7fc6791722c7f7e95a0c4e732f8209b8235d4efd1018'),
        (Equivalence.STRICT, 128, 'b9a132db65991bfa1512bf545c93b08a8efb324757be68535ef1990cb579194c'),
        (Equivalence.STRICT, 0.0, 'cbec3f3eb5f81d19e0ef4b5fedab8f97817acff90def1de430cb4e28b76d9762'),
        (Equivalence.STRICT, math.nan, '1eca275c00234aa362460618ffe1c02d8be7a3cb55d881f41a48b80420a231a0'),
        (Equivalence.STRICT, 'hello', '8b2d424e8e8bb18b8f505e50c10bac4a578d5e6f7350ab400229da52f6c8d798'),
        (Equivalence.STRICT, b'ab', '8a50a95237b0226578a41cf86fe3bc11705f3ef363b4d21b98dfadfb37143a70'),
        (Equivalence.STRICT, MISSING, '6a906da3e900f7db073b1cca5bf32e8695b330a2a1f6b9f748d4491a6d098413'),
        (Equivalence.STRICT, [1, 2], '20927b931d7cf4e8bab31cb831dcb2aba4cdaaf98bb24d3b6758b3343e8dd3dd'),
        (Equivalence.JSON, [1, 2.0], 'b03efdf417a90770ceb655acc3d7d8b560b512b64d6e75292c0794aff35bfd8d'),
        (Equivalence.JSON, {'b': 2, 'a': 1}, '5cb3678bc204d5da0884319f36c3f1189e5362e52a7171a60a8d03f2a5baa913'),
        (
            Equivalence(sequence_mode=SequenceMode.SET, strict_container_types=False),
            ['b', 'a', 'a'],
            'e068cc68cf6bbd3e68b4b0c6b483e281aac3b2d050879f50bdcccbfd52083531',
        ),
    ],
)
def test_golden_v1_digest_vectors(eq, value, expected_hex):
    # Arrange / Act
    actual_hex = eq.fingerprint_hex(value)

    # Assert
    assert actual_hex == expected_hex


def test_equivalence_remaining_branches_and_edge_cases():
    # Arrange — container subclasses for _BoundedRepr and _eq_dispatch_containers
    class MyList(list):
        pass

    class MySet(set):
        pass

    class MySet2(set):
        pass

    class MyDict(dict):
        pass

    # _BoundedRepr covers list and set subclasses
    assert 'MyList(' in _format_atom(MyList([1, 2, 3]))
    assert 'MySet(' in _format_atom(MySet({1, 2}))

    # _snapshot_ignore_key covers None, MISSING, cyclic list, NamedTuple, dict, set, frozenset, Decimal
    cyc: list[Any] = []
    cyc.append(cyc)
    with pytest.raises(ValueError, match='Circular reference'):
        Equivalence(ignore_keys=[cyc])

    eq_snap = Equivalence(
        ignore_keys=[None, MISSING, Point(1, 2), {'a': 1}, {1, 2}, frozenset({3}), Decimal('1.0')],
        normalizer=lambda v: ('D', str(v)) if isinstance(v, Decimal) else v,
    )
    assert eq_snap.equal({Point(1, 2): 'drop', Decimal('1.0'): 'drop'}, {}) is True

    # Equivalence.__repr__ prints every non-default option flag
    eq_full = Equivalence(
        ordered_mappings=True,
        key_case_sensitive=True,
        ignore_none_values=True,
        float_precision=2,
    )
    rendered = repr(eq_full)
    assert 'ordered_mappings=True' in rendered
    assert 'key_case_sensitive=True' in rendered
    assert 'ignore_none_values=True' in rendered
    assert 'float_precision=2' in rendered

    # _canon_node / _hash_scalar_or_container / _eq_nodes catch normalizer returning ancestor container
    parent_l: list[Any] = [1]
    parent_r: list[Any] = [1]
    eq_self_cycle = Equivalence(normalizer=lambda v: parent_l if v == 1 else v)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_self_cycle.canonicalize(parent_l)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_self_cycle.fingerprint(parent_l)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_self_cycle.equal(parent_l, parent_r)
    parent_r2: list[Any] = [2]
    eq_right_cycle = Equivalence(normalizer=lambda v: parent_r2 if v == 2 else v)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_right_cycle.equal([1], parent_r2)

    # _hash_scalar_or_container when normalizer projects container -> scalar
    eq_collapse = Equivalence(normalizer=lambda v: 42 if isinstance(v, list) else v)
    assert eq_collapse.fingerprint([1, 2]) == eq_collapse.fingerprint(42)

    # Large (>= 4096 bytes) streaming str, bytes, and bytearray produce exact TLV digests
    big_str = 'a' * 5000
    big_bytes = b'b' * 5000
    big_ba = bytearray(big_bytes)
    expected_str = hashlib.blake2b(
        b'\x06' + (5000).to_bytes(8, 'big') + big_str.encode('utf-8'),
        digest_size=32,
        person=b'mt.eq.v1',
    ).digest()
    expected_bytes = hashlib.blake2b(
        b'\x07' + (5000).to_bytes(8, 'big') + big_bytes,
        digest_size=32,
        person=b'mt.eq.v1',
    ).digest()
    assert Equivalence.STRICT.fingerprint(big_str) == expected_str
    assert Equivalence.STRICT.fingerprint(big_bytes) == expected_bytes
    assert Equivalence.STRICT.fingerprint(big_ba) == expected_bytes

    # _record_unique_key with canon_ignore active and colliding container keys at digest_size=1
    eq_ik_set = Equivalence(sequence_mode=SequenceMode.SET, ignore_keys=['drop'])
    d_fwd = {frozenset({i}): i for i in range(20)}
    d_rev = dict(reversed(list(d_fwd.items())))
    assert eq_ik_set.fingerprint(d_fwd, digest_size=1) == eq_ik_set.fingerprint(d_rev, digest_size=1)

    # _eq_mappings unequal-length all-str dict fast path
    assert Equivalence.STRICT.equal({'a': 1, 'b': 2}, {'a': 1}) is False

    # _eq_nodes catches right-side circular reference directly
    cyc_r: list[Any] = []
    cyc_r.append(cyc_r)
    with pytest.raises(ValueError, match='Circular reference'):
        Equivalence.STRICT.equal([[1]], [cyc_r])

    # _hash_scalar_or_container raises on non-container projected to unsupported non-container
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence(normalizer=lambda v: object()).fingerprint(1)

    # _eq_dispatch_containers subclass mismatch branches
    assert Equivalence.STRICT.equal(MyList([1]), MyDict({'a': 1})) is False
    assert Equivalence.STRICT.equal(MySet({1}), MyDict({'a': 1})) is False
    assert Equivalence.STRICT.equal(MyList([1]), 'x') is False
    assert Equivalence.STRICT.equal(MySet({1}), 'x') is False
    assert Equivalence.STRICT.equal(MySet({1}), MySet2({1})) is False
    assert Equivalence.STRICT.equal(MyDict({'a': 1}), {'a': 1}) is False
    assert Equivalence.STRICT.equal(AtomUnion([1]), 'x') is False
    assert Equivalence.STRICT.equal(MyList([1]), MyList([1])) is True
    assert Equivalence.STRICT.equal(MySet({1}), MySet({1})) is True
    assert Equivalence.STRICT.equal(MyDict({'a': 1}), MyDict({'a': 1})) is True

    # _strict_canonicalize full branch matrix (all scalar/container/subclass/projection/cycle paths)
    eq_sc_all = Equivalence(
        ignore_keys=['ignored', Decimal('9.9')],
        normalizer=lambda v: (
            ('D', str(v))
            if isinstance(v, Decimal)
            else ({'replaced': True} if isinstance(v, dict) and 'replace_me' in v else v)
        ),
    )
    sample_a = {
        'none': None,
        'missing': MISSING,
        'bool': True,
        'nan': float('nan'),
        'neg_zero': -0.0,
        'flt': 1.5,
        'bytes': b'xy',
        'list': [1, 2],
        'set': {1, 2},
        'union': AtomUnion([1, 2]),
        'nt': Point(1, 2),
        'sub_list': MyList([3]),
        'sub_set': MySet({4}),
        'sub_map': OrderedDict([('k', 1)]),
        'dec': Decimal('1.0'),
        'ignored': 'visible_val',
        'parent_proj': {'replace_me': object()},
    }
    sample_b = dict(sample_a)
    sample_b['neg_zero'] = 0.0
    sample_b['nan'] = float('-nan')
    assert eq_sc_all._strict_canonicalize(sample_a) == eq_sc_all._strict_canonicalize(sample_b)

    # _strict_canon_mapping: ignored unsupported key + duplicate strict key
    assert eq_sc_all._strict_canonicalize({Decimal('9.9'): object()}) is not None
    with pytest.raises(ValueError, match='Duplicate normalized mapping key'):
        eq_sc_all._strict_canonicalize(DuplicateKeyMapping([('a', 1), ('a', 2)]))

    # _strict_canon_projected: normalizer returning raw unchanged, cycle, and non-container projection
    eq_noop = Equivalence(normalizer=lambda v: v)
    with pytest.raises(TypeError, match='Unsupported type'):
        eq_noop._strict_canonicalize(object())
    cyc_obj_holder: dict[str, Any] = {'x': object()}
    eq_proj_cycle = Equivalence(normalizer=lambda v: cyc_obj_holder if not isinstance(v, dict) else v)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_proj_cycle._strict_canonicalize(cyc_obj_holder)
    with pytest.raises(ValueError, match='Circular reference'):
        eq_sc_all._strict_canonicalize(cyc)
    eq_proj_scalar = Equivalence(normalizer=lambda v: 'ok' if isinstance(v, Decimal) else v)
    assert eq_proj_scalar._strict_canonicalize(Decimal('2.0')) == ('projected', ('decimal', 'Decimal'), ('str', 'ok'))
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence(ignore_keys=['x'])._strict_canonicalize({'y': object()})
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence(ignore_keys=['x'], normalizer=lambda v: v)._strict_canonicalize({object(): 1})
    with pytest.raises(TypeError, match='Unsupported type'):
        Equivalence(normalizer=lambda v: object() if isinstance(v, Decimal) else v)._strict_canonicalize(
            Decimal('1.0')
        )
    shared_sub = [1, 2]
    assert Equivalence(ignore_keys=['x'])._strict_canonicalize([shared_sub, shared_sub]) is not None

    # Key valid under strict comparison yet colliding under case-insensitive ignore_keys check
    class HashableCaseDupMap(Mapping[str, int]):
        def __getitem__(self, key: str) -> int:
            return {'a': 1, 'A': 2}[key]

        def __iter__(self):
            return iter(('a', 'A'))

        def __len__(self) -> int:
            return 2

        def __hash__(self) -> int:
            return 1

        def __eq__(self, other: object) -> bool:
            return isinstance(other, HashableCaseDupMap)

    eq_ci_ik = Equivalence(ignore_keys=['x'], key_case_sensitive=False)
    assert eq_ci_ik._strict_canonicalize({HashableCaseDupMap(): 1}) is not None
