import json
import math
import pickle
from dataclasses import FrozenInstanceError, dataclass
from decimal import Decimal
from functools import reduce
from typing import Any

import pytest

from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import (
    AtomUnion,
    BoundDecisionMetric,
    DecisionMetric,
    Resolver,
    _is_exact_scalar_equal,
    _make_eq_metric_op,
)
from mappingtools.traversal import StopRule
from mappingtools.typing import MISSING


def _project_decimal(value: Any) -> Any:
    return ('Decimal', str(value)) if isinstance(value, Decimal) else value


class _MyTuple(tuple):
    pass


@dataclass
class _UnhashableDecNorm:
    tag: str

    def __call__(self, value: Any) -> Any:
        return (self.tag, str(value)) if isinstance(value, Decimal) else value


class _ArrayLike:
    def __init__(self, data: list[int]) -> None:
        self.data = data

    def __eq__(self, other: object) -> Any:
        if not isinstance(other, _ArrayLike):
            return NotImplemented
        return _ArrayLike([int(a == b) for a, b in zip(self.data, other.data, strict=True)])

    def __bool__(self) -> bool:
        raise ValueError('ambiguous truth value')


def test_atom_union_contract_immutability_pickle_and_commutativity():
    # Arrange
    eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    u1 = AtomUnion([['admin', 'ops'], ['viewer']], eq=eq)
    u2 = AtomUnion([['viewer'], ['OPS', 'admin']], eq=eq)
    u_diff = AtomUnion([['viewer'], ['admin', 'ops']], eq=eq)

    # Act / Assert
    assert not isinstance(u1, tuple)
    assert u1 != (['admin', 'ops'], ['viewer'])
    assert u1 != [['admin', 'ops'], ['viewer']]
    assert AtomUnion([1, 2]) != (1, 2)
    assert AtomUnion([1, 2]) != [1, 2]
    assert u1 == u1
    assert u1 == u_diff
    assert u1 != u2  # representative differs under strict equality
    assert len(u1) == 2
    assert ['OPS', 'ADMIN'] in u1
    assert ['guest'] not in u1
    assert object() not in u1
    assert Decimal('1.0') not in u1
    assert 'AtomUnion(' in repr(u1)

    with pytest.raises(TypeError, match='unhashable'):
        hash(u1)  # type: ignore[arg-type]

    # Frozen slots, read-only .eq property, and read-only _entries proxy
    assert u1.eq == eq
    with pytest.raises(AttributeError):
        u1.eq = Equivalence.JSON  # type: ignore[misc]
    with pytest.raises(AttributeError):
        u1._eq = Equivalence.JSON  # type: ignore[misc]
    with pytest.raises(AttributeError):
        u1._entries = {}  # type: ignore[misc]
    with pytest.raises(AttributeError):
        del u1._entries  # type: ignore[misc]
    with pytest.raises(TypeError):
        u1._entries['x'] = 1  # type: ignore[index]

    # Pickle roundtrip
    unpickled = pickle.loads(pickle.dumps(u1))
    assert unpickled == u1
    assert ['OPS', 'ADMIN'] in unpickled

    # Resolver.ALL does not unpack AtomUnion
    assert combine({'x': u1}, {'x': 'scalar'}, op=Resolver.ALL) == {'x': (u1, 'scalar')}


def test_atom_union_eq_with_normalizer_and_ignore_keys_and_contains_propagation():
    # Arrange
    eq_dec = Equivalence(normalizer=_project_decimal)
    u_dec = AtomUnion([Decimal('1.0'), Decimal('2.0')], eq=eq_dec)

    cyclic: dict[str, Any] = {}
    cyclic['self'] = cyclic
    eq_ignore = Equivalence(ignore_keys=['secret'])
    u_ignore = AtomUnion([{'a': 1, 'secret': object()}, {'a': 2, 'secret': cyclic}], eq=eq_ignore)
    u_ignore_copy = AtomUnion([{'a': 2, 'secret': cyclic}, {'a': 1, 'secret': object()}], eq=eq_ignore)

    def boom_normalizer(value: Any) -> Any:
        if value == 'BOOM':
            raise TypeError('normalizer bug')
        return value

    u_boom = AtomUnion(['ok'], eq=Equivalence(normalizer=boom_normalizer))

    # Act / Assert
    assert u_dec == u_dec
    assert u_dec == AtomUnion([Decimal('2.0'), Decimal('1.0')], eq=eq_dec)
    assert u_dec == AtomUnion([Decimal('1.0'), Decimal('2.0')], eq=eq_dec.replace(ignore_keys=['unused']))
    assert u_ignore == u_ignore_copy
    with pytest.raises(TypeError, match='normalizer bug'):
        _ = 'BOOM' in u_boom

    # ignore_keys matched via non-strict numeric, precision, sequence, and container-type options
    for eq, atom in (
        (Equivalence.JSON.replace(ignore_keys=[1]), {1.0: object(), 'a': 1}),
        (Equivalence(ignore_keys=[1.001], float_precision=2), {1.004: object(), 'a': 1}),
        (Equivalence(ignore_keys=[(1, 2)], sequence_mode=SequenceMode.SET), {(2, 1): object(), 'a': 1}),
        (Equivalence.JSON.replace(ignore_keys=[(1, 2)]), {_MyTuple((1, 2)): object(), 'a': 1}),
    ):
        u_a = AtomUnion([atom], eq=eq)
        u_b = AtomUnion([atom], eq=eq)
        assert u_a == u_b
    eq_num_1 = Equivalence(ignore_keys=[1], strict_numeric_types=False)
    eq_num_2 = Equivalence(ignore_keys=[1.0], strict_numeric_types=False)
    assert eq_num_1 == eq_num_2
    assert AtomUnion([{1: object()}], eq=eq_num_1) == AtomUnion([{1: object()}], eq=eq_num_2)

    # Mixed ignore_none_values / key_case_sensitive must NOT produce false positives
    ua = AtomUnion([{'k': object(), 'a': 1, 'b': None}], eq=Equivalence(ignore_keys=['k'], ignore_none_values=True))
    ub = AtomUnion([{'k': object(), 'a': 1}], eq=Equivalence(ignore_keys=['k'], ignore_none_values=False))
    assert ua != ub
    uc = AtomUnion([{'k': object(), 'A': 1}], eq=Equivalence(ignore_keys=['k'], key_case_sensitive=False))
    ud = AtomUnion([{'k': object(), 'a': 1}], eq=Equivalence(ignore_keys=['k'], key_case_sensitive=True))
    assert uc != ud
    assert (
        AtomUnion([{'A': Decimal('1')}], eq=Equivalence(normalizer=_project_decimal, case_sensitive=False))
        != AtomUnion([{'a': Decimal('1')}], eq=Equivalence(normalizer=_project_decimal, case_sensitive=True))
    )
    assert (
        AtomUnion(
            [{'a': Decimal('1'), 'b': None}],
            eq=Equivalence(normalizer=_project_decimal, ignore_none_values=True),
        )
        != AtomUnion(
            [{'a': Decimal('1')}],
            eq=Equivalence(normalizer=_project_decimal, ignore_none_values=False),
        )
    )

    # Unhashable value-equal callable normalizer preserves equality and pickle roundtrip
    un_1 = AtomUnion([Decimal('1.0')], eq=Equivalence(normalizer=_UnhashableDecNorm('v1')))
    un_2 = AtomUnion([Decimal('1.0')], eq=Equivalence(normalizer=_UnhashableDecNorm('v1')))
    assert un_1 == un_2
    assert pickle.loads(pickle.dumps(un_1)) == un_1


def test_resolver_union_reuse_keep_and_associativity():
    # Arrange
    eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    other_eq = Equivalence.STRICT
    union_first = Resolver.union(eq, keep='first')
    union_last = Resolver.union(eq, keep='last')

    # Act
    merged_first = union_first(['admin'], ['ADMIN'])
    merged_last = union_last(['admin'], ['ADMIN'])
    chained = reduce(union_first, [['a'], ['b'], ['A'], ['c']])
    cross_left = union_first(AtomUnion([['a'], ['A']], eq=other_eq), ['b'])
    cross_right = union_first(['b'], AtomUnion([['a'], ['A']], eq=other_eq))

    # Fast-path verification: same _eq reuses existing _entries without re-canonicalizing
    norm_calls = 0

    def spy_norm(value: Any) -> Any:
        nonlocal norm_calls
        norm_calls += 1
        return value

    spy_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False, normalizer=spy_norm)
    spy_union = Resolver.union(spy_eq, keep='first')
    acc = spy_union(['a'], ['b'])
    norm_calls = 0
    acc_next = spy_union(acc, ['c'])
    assert norm_calls == 2  # only ['c'] and 'c' are canonicalized; acc entries are reused

    # ignore_keys=[True] vs [1] must NOT share the fast path
    eq_int = Equivalence(ignore_keys=[1])
    eq_bool = Equivalence(ignore_keys=[True])
    no_poison = Resolver.union(eq_bool)(AtomUnion([{1: 'a'}, {}], eq=eq_int), {})

    # Assert
    assert list(merged_first) == [['admin']]
    assert list(merged_last) == [['ADMIN']]
    assert list(chained) == [['a'], ['b'], ['c']]
    assert list(cross_left) == [['a'], ['b']]
    assert list(cross_right) == [['b'], ['a']]
    assert list(acc_next) == [['a'], ['b'], ['c']]
    assert len(no_poison) == 2

    # Associativity for keep='first' and keep='last', including equivalent distinct atoms
    for fn in (union_first, union_last):
        for triple in ((['x'], ['y'], ['z']), (['a'], ['A'], ['b'])):
            a, b, c = triple
            assert fn(fn(a, b), c) == fn(a, fn(b, c))

    # Validation
    with pytest.raises(TypeError, match='Equivalence'):
        Resolver.union('bad')  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='keep'):
        Resolver.union(eq, keep='invalid')  # type: ignore[arg-type]


def test_resolver_strict_with_equivalence_and_bounded_error():
    # Arrange
    eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    t1 = {'tags': ['admin', 'ops']}
    t2 = {'tags': ['OPS', 'admin']}

    # Act
    res_first = combine(t1, t2, op=Resolver.strict(eq, keep='first'), stop_when=StopRule.at_key('tags'))
    res_last = combine(t1, t2, op=Resolver.strict(eq, keep='last'), stop_when=StopRule.at_key('tags'))

    # Assert
    assert res_first['tags'] is t1['tags']
    assert res_last['tags'] is t2['tags']

    huge_left = {'tags': list(range(500))}
    huge_right = {'tags': list(range(500, 1000))}
    with pytest.raises(ValueError, match='Strict conflict detected') as exc_info:
        combine(huge_left, huge_right, op=Resolver.strict(eq), stop_when=StopRule.at_key('tags'))
    assert '...' in str(exc_info.value)

    with pytest.raises(TypeError, match='Equivalence'):
        Resolver.strict('bad')  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='keep'):
        Resolver.strict(eq, keep='middle')  # type: ignore[arg-type]


def test_all_bound_decision_metrics_preserve_keys_and_semantics():
    # Arrange
    tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    metrics_spec = [m.with_equivalence(tag_eq) for m in DecisionMetric]
    t1 = {'tags': ['admin', 'ops'], 'only_left': 'Alice', 'diff': ['a']}
    t2 = {'tags': ['OPS', 'admin'], 'only_right': 'Bob', 'diff': ['b']}

    # Act
    combined, metrics = combine(
        t1,
        t2,
        op=Resolver.LAST,
        decision_metrics=metrics_spec,
        stop_when=StopRule.at_key('tags', 'diff'),
    )

    # Assert
    assert all(isinstance(m, BoundDecisionMetric) for m in metrics_spec)
    assert set(metrics.keys()) == {'AUDIT', 'CHANGELOG', 'CHANGE_COUNT', 'CONFLICT_COUNT', 'PROVENANCE'}
    assert combined['tags'] is t2['tags']
    assert metrics['AUDIT']['tags'] == 'clean'
    assert metrics['AUDIT']['diff'].startswith('conflict: ')
    assert metrics['CHANGELOG'] == {
        'tags': 'unchanged',
        'only_left': 'unchanged',
        'diff': 'updated',
        'only_right': 'added',
    }
    assert metrics['CHANGE_COUNT'] == {'tags': 0, 'only_left': 0, 'diff': 1, 'only_right': 1}
    assert metrics['CONFLICT_COUNT'] == {'tags': 0, 'only_left': 0, 'diff': 1, 'only_right': 0}
    assert metrics['PROVENANCE'] == {'tags': 1, 'only_left': 0, 'diff': 1, 'only_right': 1}


def test_provenance_scalar_determinism_and_audit_truncation():
    # Arrange
    raw = '{"small": 256, "big": 257, "flag": true, "pi": 3.14, "s": "foo"}'
    t1 = json.loads(raw)
    t2 = json.loads(raw)
    prov_strict = DecisionMetric.PROVENANCE.with_equivalence(Equivalence.STRICT)
    prov_ci = DecisionMetric.PROVENANCE.with_equivalence(Equivalence(case_sensitive=False))
    prov_json = DecisionMetric.PROVENANCE.with_equivalence(Equivalence.JSON)
    audit_strict = DecisionMetric.AUDIT.with_equivalence(Equivalence.STRICT)

    # Act
    _, m_strict = combine(t1, t2, Resolver.LAST, [prov_strict])
    _, m_ci = combine({'name': 'Alice'}, {'name': 'alice'}, Resolver.LAST, [prov_ci])
    _, m_json = combine({'n': 1}, {'n': 1.0}, Resolver.LAST, [prov_json])
    _, m_union = combine({'x': 1}, {'x': 2}, Resolver.union(Equivalence.STRICT), [prov_strict])

    # Assert
    assert m_strict['PROVENANCE'] == {'small': 0, 'big': 0, 'flag': 0, 'pi': 0, 's': 0}
    assert prov_strict(math.nan, math.nan, math.nan) == 0
    assert prov_json(1.0, 1, int(1.0)) == 1
    assert prov_json(1000.0, int('1000'), int(1000.0)) == 1
    assert prov_ci('A', 'a', chr(97)) == 1
    assert prov_ci('Alice', 'alice', 'Alice'.lower()) == 1
    assert prov_strict(tuple(range(1, 3)), tuple(range(1, 3)), tuple(range(1, 3))) == 0
    assert prov_strict((), (), ()) == 0
    assert m_ci['PROVENANCE'] == {'name': 1}
    assert m_json['PROVENANCE'] == {'n': 1}
    assert m_union['PROVENANCE'] == {'x': None}
    assert prov_strict('a', 'b', 'a') == 0
    assert prov_strict('a', 'b', 'b') == 1
    assert prov_strict('a', 'b', 'c') is None

    # ArrayLike objects with non-bool __eq__ must not crash bound PROVENANCE
    arr_eq = Equivalence(normalizer=lambda v: v.data if isinstance(v, _ArrayLike) else v)
    arr_prov = DecisionMetric.PROVENANCE.with_equivalence(arr_eq)
    a1, a2 = _ArrayLike([1, 2]), _ArrayLike([1, 2])
    assert arr_prov(a1, a2, a2) == 1
    with pytest.raises(TypeError, match='Unsupported type'):
        prov_strict(Decimal('1'), Decimal('2'), Decimal('2'))

    audit_msg = audit_strict(list(range(200)), list(range(200, 400)), list(range(200, 400)))
    assert '...' in audit_msg


def test_bound_decision_metric_custom_name_equality_pickle_and_validation():
    # Arrange
    ci = Equivalence(case_sensitive=False)
    strict = Equivalence.STRICT
    m_ci = DecisionMetric.CONFLICT_COUNT.with_equivalence(ci, name='CI_CONFLICTS')
    m_ci_dup = DecisionMetric.CONFLICT_COUNT.with_equivalence(ci, name='CI_CONFLICTS')
    m_strict = DecisionMetric.CONFLICT_COUNT.with_equivalence(strict, name='STRICT_CONFLICTS')
    m_change = DecisionMetric.CHANGE_COUNT.with_equivalence(ci)

    # Act
    _combined, metrics = combine({'name': 'Alice'}, {'name': 'alice'}, Resolver.LAST, [m_ci, m_strict])
    of_tree = m_ci.of({'a': 1, 'b': MISSING}, side=1)

    # Assert
    assert m_ci.__name__ == 'CI_CONFLICTS'
    assert m_ci == m_ci_dup
    assert hash(m_ci) == hash(m_ci_dup)
    assert '<function' not in repr(m_ci)
    assert '0x' not in repr(m_ci)
    assert pickle.loads(pickle.dumps(m_ci)) == m_ci
    assert m_ci.operator(t1=1, t2=2, resolved=2) == 1

    with pytest.raises(FrozenInstanceError):
        m_ci.extra = 1  # type: ignore[attr-defined]
    with pytest.raises(FrozenInstanceError):
        del m_ci.extra  # type: ignore[attr-defined]
    assert metrics['CI_CONFLICTS'] == {'name': 0}
    assert metrics['STRICT_CONFLICTS'] == {'name': 1}
    assert of_tree == {'a': 0, 'b': MISSING}
    assert m_change('Alice', MISSING, 'Alice') == 0

    with pytest.raises(TypeError, match='Equivalence'):
        DecisionMetric.AUDIT.with_equivalence('bad')  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='str or None'):
        DecisionMetric.AUDIT.with_equivalence(ci, name=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='non-empty'):
        DecisionMetric.AUDIT.with_equivalence(ci, name='')


def test_end_to_end_union_in_combine():
    # Arrange
    tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)

    # Act
    unioned = combine(
        {'tags': ['admin', 'ops']},
        {'tags': ['viewer']},
        stop_when=StopRule.at_key('tags'),
        op=Resolver.union(tag_eq),
    )

    # Assert
    assert unioned == {'tags': AtomUnion([['admin', 'ops'], ['viewer']], eq=tag_eq)}


def test_resolver_and_bound_metric_branch_coverage():
    # Arrange
    eq_strict = Equivalence.STRICT
    eq_json = Equivalence.JSON
    prov_strict = DecisionMetric.PROVENANCE.with_equivalence(eq_strict)
    prov_json = DecisionMetric.PROVENANCE.with_equivalence(eq_json)

    # _is_exact_scalar_equal for None and MISSING
    assert _is_exact_scalar_equal(None, None) is True
    assert _is_exact_scalar_equal(None, 1) is False
    assert _is_exact_scalar_equal(MISSING, MISSING) is True
    assert _is_exact_scalar_equal(MISSING, 1) is False

    # AtomUnion.__eq__ length mismatch and same-STRICT fast path
    assert AtomUnion([1, 2]) != AtomUnion([1])
    assert AtomUnion([1, 2], eq=eq_strict) == AtomUnion([2, 1], eq=eq_strict)

    # PROVENANCE on dict containers (identity-first and fresh)
    d1, d2 = {'a': 1}, {'a': 2}
    assert prov_strict(d1, d2, d1) == 0
    assert prov_strict(d1, d2, d2) == 1
    assert prov_strict(d1, d2, {'a': 1}) == 0
    assert prov_strict(d1, d2, {'a': 2}) == 1
    assert prov_strict(d1, d2, {'a': 3}) is None

    # PROVENANCE when normalizer equates None with a non-None scalar
    eq_none_zero = Equivalence(normalizer=lambda v: 0 if v is None else v)
    prov_nz = DecisionMetric.PROVENANCE.with_equivalence(eq_none_zero)
    assert prov_nz(None, 0, None) == 0

    # PROVENANCE on custom non-scalar non-tuple/frozenset projected objects
    class Token:
        def __init__(self, tag: str) -> None:
            self.tag = tag

    eq_tok = Equivalence(normalizer=lambda v: v.tag if isinstance(v, Token) else v)
    prov_tok = DecisionMetric.PROVENANCE.with_equivalence(eq_tok)
    tok1, tok2, tok3 = Token('x'), Token('x'), Token('x')
    assert prov_tok(tok1, tok2, tok1) == 0
    assert prov_tok(tok1, tok2, tok2) == 1
    assert prov_tok(tok1, tok2, tok3) == 0

    # PROVENANCE when resolved is t2 (not equal to t1), equal to t2, or neither
    assert prov_json({'a': 1}, {'a': 2}, {'a': 2}) == 1
    assert prov_strict('a', 'b', 'b') == 1
    assert prov_strict('a', 'b', 'c') is None

    # PROVENANCE scalar tie-break where eq.equal(resolved, t1) is True with distinct scalar values
    eq_ci = Equivalence(case_sensitive=False)
    prov_ci = DecisionMetric.PROVENANCE.with_equivalence(eq_ci)
    assert prov_ci('Alice', 'alice', 'ALICE') == 0

    # _make_eq_metric_op unsupported metric name
    with pytest.raises(ValueError, match='Unsupported DecisionMetric'):
        _make_eq_metric_op('NO_SUCH_METRIC', eq_strict)

    # BoundDecisionMetric direct validation
    with pytest.raises(TypeError, match='metric must be DecisionMetric'):
        BoundDecisionMetric('AUDIT', eq_strict, 'AUDIT')  # type: ignore[arg-type]
    with pytest.raises(TypeError, match='name must be str'):
        BoundDecisionMetric(DecisionMetric.AUDIT, eq_strict, 123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='non-empty'):
        BoundDecisionMetric(DecisionMetric.AUDIT, eq_strict, '')
