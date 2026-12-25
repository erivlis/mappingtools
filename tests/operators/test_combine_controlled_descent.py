from collections import OrderedDict, defaultdict

import pytest

from mappingtools.operators import combine
from mappingtools.resolvers import DecisionMetric, Resolver
from mappingtools.traversal import ANY, PathContext, StopRule
from mappingtools.typing import MISSING


def test_combine_validates_stop_when_eagerly():
    # Arrange / Act / Assert
    for t1, t2 in ((MISSING, MISSING), (1, 2), ({'a': 1}, [1])):
        with pytest.raises(TypeError, match='stop_when'):
            combine(t1, t2, stop_when='invalid')  # type: ignore[arg-type]


def test_combine_stop_when_strictly_binary_domain():
    # Arrange
    calls = []

    def spy(t1, t2, ctx):
        calls.append((type(t1).__name__, type(t2).__name__, ctx.lineage))
        return False

    t1 = {'shared_dict': {'x': 1}, 'only_left': {'y': 2}, 'mismatch': {'z': 3}, 'scalar': 1, 'lst': [1]}
    t2 = {'shared_dict': {'x': 2}, 'only_right': {'w': 4}, 'mismatch': [3], 'scalar': 2, 'lst': [2]}

    # Act
    combine(t1, t2, stop_when=spy)

    # Assert
    assert calls == [
        ('dict', 'dict', ()),
        ('dict', 'dict', ('shared_dict',)),
        ('list', 'list', ('lst',)),
    ]


def test_combine_stop_when_fast_path_skips_context_allocation():
    # Arrange
    seen_contexts = []

    class NoContextRule(StopRule):
        needs_context = False

        def __call__(self, t1, t2, ctx):
            seen_contexts.append(ctx)
            return False

    rule = NoContextRule()
    t1 = {'a': {'b': {'c': [1]}}}
    t2 = {'a': {'b': {'c': [2]}}}

    # Act
    result = combine(t1, t2, stop_when=rule)

    # Assert
    assert result == {'a': {'b': {'c': [2]}}}
    assert len(seen_contexts) == 4
    assert all(ctx is seen_contexts[0] and ctx == PathContext() for ctx in seen_contexts)


def test_combine_stop_when_deep_matches_none():
    # Arrange
    t1 = {'a': {'x': 1}, 'tags': ['admin', 'ops']}
    t2 = {'a': {'y': 2}, 'tags': ['viewer']}

    # Act
    res_none = combine(t1, t2, stop_when=None)
    res_deep = combine(t1, t2, stop_when=StopRule.DEEP)

    # Assert
    assert res_none == res_deep == {'a': {'x': 1, 'y': 2}, 'tags': ['viewer', 'ops']}


def test_combine_stop_when_propagates_exceptions_fail_fast():
    # Arrange
    def boom(_t1, _t2, _ctx):
        raise RuntimeError('predicate failed')

    # Act / Assert
    with pytest.raises(RuntimeError, match='predicate failed'):
        combine({'a': 1}, {'a': 2}, stop_when=boom)


def test_combine_mappings_only_and_shallow_presets():
    # Arrange
    t1 = {'user': {'name': 'Alice', 'roles': ['admin', 'ops']}, 'flags': {'dark': True}}
    t2 = {'user': {'roles': ['viewer']}, 'flags': {'beta': True}}

    # Act
    mappings_only = combine(t1, t2, stop_when=StopRule.MAPPINGS_ONLY)
    shallow = combine(t1, t2, stop_when=StopRule.SHALLOW)

    # Assert
    assert mappings_only == {'user': {'name': 'Alice', 'roles': ['viewer']}, 'flags': {'dark': True, 'beta': True}}
    assert shallow == {'user': {'roles': ['viewer']}, 'flags': {'beta': True}}


def test_combine_value_object_and_discriminated_union_metrics():
    # Arrange
    t1 = {
        'price': {'amount': 100, 'currency': 'USD'},
        'shape': {'type': 'circle', 'r': 5},
        'meta': {'v': 1},
    }
    t2 = {
        'price': {'amount': 90, 'currency': 'EUR'},
        'shape': {'type': 'rect', 'w': 3, 'h': 4},
        'meta': {'v': 2},
    }
    rule = StopRule.has_keys('amount', 'currency') | StopRule.diff_key('type')

    # Act
    combined, metrics = combine(
        t1,
        t2,
        op=Resolver.LAST,
        decision_metrics=[DecisionMetric.AUDIT, DecisionMetric.CONFLICT_COUNT, DecisionMetric.PROVENANCE],
        stop_when=rule,
    )

    # Assert
    assert combined == {
        'price': {'amount': 90, 'currency': 'EUR'},
        'shape': {'type': 'rect', 'w': 3, 'h': 4},
        'meta': {'v': 2},
    }
    assert metrics['CONFLICT_COUNT'] == {'price': 1, 'shape': 1, 'meta': {'v': 1}}
    assert metrics['PROVENANCE'] == {'price': 1, 'shape': 1, 'meta': {'v': 1}}
    assert metrics['AUDIT']['price'].startswith('conflict: ')
    assert metrics['AUDIT']['shape'].startswith('conflict: ')
    assert metrics['AUDIT']['meta'] == {'v': 'conflict: `1` vs `2` -> `2`'}


def test_combine_mark_resolver_preserves_decision_metrics():
    # Arrange
    t1 = {'a': 1, 'b': {'x': 1}}
    t2 = {'a': 99, 'b': {'x': 1}}

    # Act
    combined, metrics = combine(
        t1,
        t2,
        op=Resolver.MARK,
        decision_metrics=[DecisionMetric.AUDIT, DecisionMetric.CONFLICT_COUNT],
        stop_when=StopRule.at_key('b'),
    )

    # Assert
    assert combined == {'a': {'__conflict__': (1, 99)}, 'b': {'__conflict__': ({'x': 1}, {'x': 1})}}
    assert metrics['AUDIT'] == {
        'a': "conflict: `1` vs `99` -> `{'__conflict__': (1, 99)}`",
        'b': 'clean',
    }
    assert metrics['CONFLICT_COUNT'] == {'a': 1, 'b': 0}


def test_combine_provenance_identity_first_on_bool_vs_int_containers():
    # Arrange
    t1 = {'item': {'type': True}}
    t2 = {'item': {'type': 1}}

    # Act
    combined, metrics = combine(
        t1,
        t2,
        op=Resolver.LAST,
        decision_metrics=[DecisionMetric.PROVENANCE],
        stop_when=StopRule.diff_key('type'),
    )

    # Assert
    assert combined['item'] is t2['item']
    assert metrics['PROVENANCE'] == {'item': 1}


def test_combine_void_resolver_dict_list_and_root():
    # Arrange
    t1 = {'a': 1, 'b': 2, 'lst': [10, 20]}
    t2 = {'a': 9, 'lst': [30]}

    # Act
    combined, metrics = combine(t1, t2, Resolver.VOID, [DecisionMetric.PROVENANCE, DecisionMetric.CONFLICT_COUNT])
    root_combined, root_metrics = combine(
        {'x': 1}, {'x': 2}, Resolver.VOID, [DecisionMetric.PROVENANCE], stop_when=StopRule.from_depth(0)
    )

    # Assert
    assert combined == {'b': 2, 'lst': [MISSING, 20]}
    assert metrics['PROVENANCE'] == {'b': 0, 'lst': [MISSING, 0]}
    assert metrics['CONFLICT_COUNT'] == {'b': 0, 'lst': [MISSING, 0]}
    assert root_combined is MISSING
    assert root_metrics == {'PROVENANCE': MISSING}


def test_combine_returns_live_container_references():
    # Arrange
    left_only = {'k': 1}
    right_atom = {'amount': 50, 'currency': 'GBP'}
    t1 = {'only': left_only, 'price': {'amount': 10, 'currency': 'USD'}}
    t2 = {'price': right_atom}

    # Act
    combined = combine(t1, t2, stop_when=StopRule.has_keys('amount', 'currency'))

    # Assert
    assert combined['only'] is left_only
    assert combined['price'] is right_atom


def test_combine_dict_subclass_descends_unless_stopped():
    # Arrange
    t1 = OrderedDict([('a', OrderedDict([('x', 1)]))])
    t2 = OrderedDict([('a', OrderedDict([('y', 2)]))])
    dd1 = defaultdict(int, {'a': 1})
    dd2 = defaultdict(int, {'b': 2})

    # Act
    descended = combine(t1, t2)
    stopped = combine(t1, t2, stop_when=StopRule.from_depth(1) & StopRule.of_type(OrderedDict))
    merged_dd = combine(dd1, dd2)

    # Assert
    assert type(descended) is dict
    assert type(descended['a']) is dict
    assert descended == {'a': {'x': 1, 'y': 2}}
    assert stopped['a'] is t2['a']
    assert type(merged_dd) is dict
    assert merged_dd == {'a': 1, 'b': 2}


def test_combine_empty_reset_and_root_guard():
    # Arrange
    t1 = {'tags': ['admin']}
    t2 = {'tags': []}

    # Act
    res_raw = combine(t1, t2, stop_when=StopRule.EMPTY)
    res_root_empty_raw = combine({}, {'a': 1}, stop_when=StopRule.EMPTY)
    res_root_empty_guarded = combine({}, {'a': 1}, stop_when=StopRule.from_depth(1) & StopRule.EMPTY)

    # Assert
    assert res_raw == {'tags': []}
    assert res_root_empty_raw == {'a': 1}
    assert combine({'a': 1}, {}, stop_when=StopRule.EMPTY) == {}
    assert res_root_empty_guarded == {'a': 1}
    assert combine({'a': 1}, {}, stop_when=StopRule.from_depth(1) & StopRule.EMPTY) == {'a': 1}


def test_combine_standalone_negation_root_stop():
    # Arrange
    t1 = {'config': {'a': 1}, 'other': 1}
    t2 = {'config': {'b': 2}, 'other': 2}

    # Act
    result = combine(t1, t2, stop_when=~StopRule.at_key('config'))

    # Assert
    assert result is t2


def test_combine_at_with_wildcard_path():
    # Arrange
    t1 = {'users': [{'address': {'city': 'TLV', 'zip': '1'}}]}
    t2 = {'users': [{'address': {'city': 'NYC'}}]}

    # Act
    result = combine(t1, t2, stop_when=StopRule.at('users') / ANY / 'address')

    # Assert
    assert result == {'users': [{'address': {'city': 'NYC'}}]}


def test_combine_associativity_boundaries():
    # Arrange — Axis 2 and exact list type are associative under Resolver.LAST
    a = {'x': {'p': 1, 'q': 2}, 'tags': [1, 2]}
    b = {'x': {'p': 3}, 'tags': [3]}
    c = {'x': {'r': 4}, 'tags': [4, 5]}
    for rule in (StopRule.MAPPINGS_ONLY, StopRule.SHALLOW, StopRule.at('x')):
        left_assoc = combine(combine(a, b, stop_when=rule), c, stop_when=rule)
        right_assoc = combine(a, combine(b, c, stop_when=rule), stop_when=rule)
        assert left_assoc == right_assoc

    # Content-dependent rules (Axes 3 & 4) and subtype rules break associativity
    class SubDict(dict):
        pass

    cases = [
        (
            StopRule.diff_key('type'),
            {'type': 'circle', 'r': 5, 'color': 'red'},
            {'type': 'rect', 'w': 3},
            {'type': 'circle', 'r': 10},
        ),
        (StopRule.EMPTY, {'a': 1}, {}, {'c': 3}),
        (StopRule.has_keys('k'), {'a': 1}, {'k': 2}, {'c': 3}),
        (StopRule.of_type(SubDict), {'a': 1}, SubDict(b=2), {'c': 3}),
    ]
    for rule, x, y, z in cases:
        left_assoc = combine(combine(x, y, stop_when=rule), z, stop_when=rule)
        right_assoc = combine(x, combine(y, z, stop_when=rule), stop_when=rule)
        assert left_assoc != right_assoc
