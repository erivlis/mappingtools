from dataclasses import FrozenInstanceError
from functools import reduce

import pytest

from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import AtomUnion, BoundDecisionMetric, DecisionMetric, Resolver
from mappingtools.traversal import StopRule
from mappingtools.typing import MISSING


def test_atom_union_contract_and_commutativity():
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
    assert u1 == u_diff
    assert u1 != u2  # representative differs under strict equality
    assert len(u1) == 2
    assert ['OPS', 'ADMIN'] in u1
    assert ['guest'] not in u1
    assert 'AtomUnion(' in repr(u1)

    with pytest.raises(TypeError, match='unhashable'):
        hash(u1)  # type: ignore[arg-type]

    # Resolver.ALL does not unpack AtomUnion
    assert combine({'x': u1}, {'x': 'scalar'}, op=Resolver.ALL) == {'x': (u1, 'scalar')}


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
    cross_eq = union_first(AtomUnion([['a'], ['A']], eq=other_eq), ['b'])

    # Fast-path verification: same _eq reuses existing _entries without re-canonicalizing
    acc = union_first(['a'], ['b'])
    acc_next = union_first(acc, ['c'])

    # Assert
    assert list(merged_first) == [['admin']]
    assert list(merged_last) == [['ADMIN']]
    assert list(chained) == [['a'], ['b'], ['c']]
    assert len(cross_eq) == 2
    assert list(acc_next) == [['a'], ['b'], ['c']]

    # Associativity for keep='first' and keep='last'
    for fn in (union_first, union_last):
        a, b, c = ['x'], ['y'], ['z']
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


def test_bound_decision_metric_custom_name_of_and_validation():
    # Arrange
    ci = Equivalence(case_sensitive=False)
    strict = Equivalence.STRICT
    m_ci = DecisionMetric.CONFLICT_COUNT.with_equivalence(ci, name='CI_CONFLICTS')
    m_strict = DecisionMetric.CONFLICT_COUNT.with_equivalence(strict, name='STRICT_CONFLICTS')
    m_change = DecisionMetric.CHANGE_COUNT.with_equivalence(ci)

    # Act
    _combined, metrics = combine({'name': 'Alice'}, {'name': 'alice'}, Resolver.LAST, [m_ci, m_strict])
    of_tree = m_ci.of({'a': 1, 'b': MISSING}, side=1)

    # Assert
    assert m_ci.__name__ == 'CI_CONFLICTS'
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
