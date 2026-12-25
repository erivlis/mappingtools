import copy
import pickle
from dataclasses import FrozenInstanceError
from enum import StrEnum

import pytest

from mappingtools.optics import Lens
from mappingtools.traversal import (
    ANY,
    PathContext,
    StopPredicate,
    StopRule,
    TraversalMode,
    TraversalModeRegistry,
    traversal_mode,
)
from mappingtools.typing import CombineContainer


def test_traversal_package_exports_are_backwards_compatible():
    # Arrange / Act / Assert
    assert TraversalMode.MAPPING.value == 'mapping'
    assert TraversalModeRegistry is not None
    assert callable(traversal_mode)
    assert StopPredicate is not None
    assert CombineContainer is not None


def test_path_context_properties_and_lens():
    # Arrange
    root = PathContext()
    none_key_ctx = root.child(None)
    nested = root.child('users').child(0).child('address')
    data = {'users': [{'address': {'city': 'TLV'}}]}

    # Act / Assert
    assert root.lineage == ()
    assert root.depth == 0
    assert root.key is None
    assert root.lens.get(data) == data
    assert root.lens.set(data, {'replaced': True}) == {'replaced': True}

    assert none_key_ctx.depth == 1
    assert none_key_ctx.key is None

    assert nested.lineage == ('users', 0, 'address')
    assert nested.depth == 3
    assert nested.key == 'address'
    assert isinstance(nested.lens, Lens)
    assert nested.lens.get(data) == {'city': 'TLV'}


def test_immutability_of_path_context_and_presets():
    # Arrange
    ctx = PathContext(('a',))

    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        ctx.lineage = ('b',)  # type: ignore[misc]

    for preset in (StopRule.DEEP, StopRule.MAPPINGS_ONLY, StopRule.SHALLOW, StopRule.EMPTY):
        with pytest.raises(FrozenInstanceError):
            preset.extra = 1  # type: ignore[attr-defined]


def test_any_wildcard_preserves_identity_across_copy_and_pickle():
    # Arrange
    rule = StopRule.at('users') / ANY / 'address'

    # Act
    copied_any = copy.copy(ANY)
    deepcopied_any = copy.deepcopy(ANY)
    unpickled_any = pickle.loads(pickle.dumps(ANY))
    deepcopied_rule = copy.deepcopy(rule)

    # Assert
    assert copied_any is ANY
    assert deepcopied_any is ANY
    assert unpickled_any is ANY
    assert repr(ANY) == 'ANY'
    assert deepcopied_rule({}, {}, PathContext(('users', 42, 'address'))) is True
    assert deepcopied_rule({}, {}, PathContext(('users', 42, 'name'))) is False


def test_presets_and_needs_context_hints():
    # Arrange
    root = PathContext()
    depth1 = root.child('a')

    # Act / Assert
    assert StopRule.DEEP.needs_context is False
    assert StopRule.MAPPINGS_ONLY.needs_context is False
    assert StopRule.EMPTY.needs_context is False
    assert StopRule.SHALLOW.needs_context is True
    assert StopRule.has_keys('a').needs_context is False
    assert StopRule.diff_key('type').needs_context is False
    assert StopRule.of_type(dict).needs_context is False
    assert StopRule.at('a').needs_context is True
    assert StopRule.under('a').needs_context is True
    assert StopRule.at_key('a').needs_context is True
    assert StopRule.from_depth(2).needs_context is True

    assert StopRule.DEEP({}, {}, root) is False
    assert StopRule.DEEP([], [], depth1) is False
    assert StopRule.MAPPINGS_ONLY({}, {}, root) is False
    assert StopRule.MAPPINGS_ONLY([], [], root) is True
    assert StopRule.SHALLOW({}, {}, root) is False
    assert StopRule.SHALLOW({}, {}, depth1) is True
    assert StopRule.EMPTY({}, {'a': 1}, root) is True
    assert StopRule.EMPTY([1], [], root) is True
    assert StopRule.EMPTY({'a': 1}, {'b': 2}, root) is False


def test_of_type_rule_and_subtype_matching():
    # Arrange
    class SubDict(dict):
        pass

    rule = StopRule.of_type(SubDict)
    root = PathContext()

    # Act / Assert
    assert rule(SubDict(a=1), {'a': 2}, root) is True
    assert rule({'a': 1}, SubDict(a=2), root) is True
    assert rule(SubDict(a=1), SubDict(a=2), root) is True
    assert rule({'a': 1}, {'a': 2}, root) is False


def test_path_rules_at_under_and_truediv():
    # Arrange
    exact_root = StopRule.at()
    exact_path = StopRule.at('users') / ANY / 'meta'
    prefix_path = StopRule.under('meta')
    intersected = prefix_path & StopRule.of_type(list)

    # Act / Assert
    assert exact_root({}, {}, PathContext()) is True
    assert exact_root({}, {}, PathContext(('a',))) is False

    assert exact_path({}, {}, PathContext(('users', 0, 'meta'))) is True
    assert exact_path({}, {}, PathContext(('users', 0, 'meta', 'extra'))) is False

    assert prefix_path({}, {}, PathContext(('meta',))) is True
    assert prefix_path({}, {}, PathContext(('meta', 'nested'))) is True
    assert prefix_path({}, {}, PathContext(('other',))) is False

    assert intersected([], [], PathContext(('meta', 'tags'))) is True
    assert intersected({}, {}, PathContext(('meta', 'inner'))) is False


def test_path_segment_bool_int_and_none_traps():
    # Arrange
    false_path = StopRule.at('items', False)
    true_key = StopRule.at_key(True)
    none_key = StopRule.at_key(None)

    # Act / Assert
    assert false_path({}, {}, PathContext(('items', False))) is True
    assert false_path({}, {}, PathContext(('items', 0))) is False

    assert true_key({}, {}, PathContext(('items', True))) is True
    assert true_key({}, {}, PathContext(('items', 1))) is False

    assert none_key({}, {}, PathContext()) is False
    assert none_key({}, {}, PathContext((None,))) is True
    assert none_key({}, {}, PathContext(('a', None))) is True


def test_from_depth_values():
    # Arrange / Act / Assert
    assert StopRule.from_depth(0)({}, {}, PathContext()) is True
    assert StopRule.from_depth(1)({}, {}, PathContext()) is False
    assert StopRule.from_depth(1)({}, {}, PathContext(('a',))) is True
    assert StopRule.from_depth(2)({}, {}, PathContext(('a',))) is False
    assert StopRule.from_depth(2)({}, {}, PathContext(('a', 'b'))) is True


def test_has_keys_and_diff_key_edge_cases():
    # Arrange
    class Color(StrEnum):
        RED = 'red'

    shared_nan = float('nan')
    has_amount = StopRule.has_keys('amount', 'currency')
    diff_type = StopRule.diff_key('type')
    root = PathContext()

    # Act / Assert
    assert has_amount({'amount': 10, 'currency': 'USD'}, {'amount': 20}, root) is True
    assert has_amount({'amount': 10}, {'amount': 20, 'currency': 'EUR'}, root) is True
    assert has_amount({'amount': 10}, {'amount': 20}, root) is False
    assert has_amount([1], [2], root) is False

    assert diff_type({'a': 1}, {'b': 2}, root) is False
    assert diff_type({'type': 'circle'}, {'r': 5}, root) is True
    assert diff_type({'r': 5}, {'type': 'circle'}, root) is True
    assert diff_type({'type': 'circle'}, {'type': 'rect'}, root) is True
    assert diff_type({'type': shared_nan}, {'type': shared_nan}, root) is False
    assert diff_type({'type': float('nan')}, {'type': float('nan')}, root) is True
    assert diff_type({'type': Color.RED}, {'type': 'red'}, root) is False
    assert diff_type({'type': 1}, {'type': 1.0}, root) is False
    assert diff_type({'type': True}, {'type': 1}, root) is True
    assert diff_type({'type': False}, {'type': 0}, root) is True
    assert diff_type([1], [2], root) is False


@pytest.mark.parametrize('scalar', [0, '', False, None, 42])
def test_content_rules_are_scalar_safe(scalar):
    # Arrange
    root = PathContext()

    # Act / Assert
    assert StopRule.EMPTY(scalar, scalar, root) is False
    assert StopRule.has_keys('k')(scalar, scalar, root) is False
    assert StopRule.diff_key('k')(scalar, scalar, root) is False


def test_combinators_flattening_negation_and_precedence():
    # Arrange
    def always_false(_t1, _t2, _ctx):
        return False

    def always_true(_t1, _t2, _ctx):
        return True

    r1 = StopRule.of_type(list)
    r2 = StopRule.at_key('tags')
    root = PathContext()

    # Act
    or_with_callable = always_false | r1
    and_with_callable = always_true & r1
    negated = ~r2
    double_negated = ~negated
    folded = StopRule.DEEP
    for i in range(1000):
        folded = folded | StopRule.at_key(f"k_{i}")
    folded_and = StopRule.DEEP
    for _ in range(1000):
        folded_and = folded_and & (~StopRule.of_type(list))

    # Assert
    assert or_with_callable([], [], root) is True
    assert or_with_callable({}, {}, root) is False
    assert and_with_callable([], [], root) is True
    assert and_with_callable({}, {}, root) is False
    assert double_negated is r2
    assert negated({}, {}, root) is True
    assert (StopRule.of_type(list) | StopRule.has_keys('a')).needs_context is False
    assert (StopRule.of_type(list) | StopRule.at_key('a')).needs_context is True
    assert (~StopRule.of_type(list)).needs_context is False
    assert (~StopRule.at_key('a')).needs_context is True
    assert folded({}, {}, PathContext(('k_999',))) is True
    assert folded({}, {}, PathContext(('missing',))) is False
    assert folded_and({}, {}, root) is False

    # Precedence & invalid operands
    assert (~(StopRule.at('a') / 'b'))({}, {}, PathContext(('a', 'b'))) is False
    with pytest.raises(TypeError):
        _ = ~StopRule.at('a') / 'b'  # type: ignore[operator]
    with pytest.raises(TypeError, match='Cannot append a StopRule'):
        _ = StopRule.at('a') / StopRule.at('b')
    with pytest.raises(TypeError):
        _ = StopRule.of_type(list) | 'bad'  # type: ignore[operator]
    with pytest.raises(TypeError):
        _ = StopRule.of_type(list) & 123  # type: ignore[operator]
    with pytest.raises(TypeError):
        _ = StopRule('not_callable')  # type: ignore[arg-type]


def test_rule_factories_eager_validation():
    # Arrange / Act / Assert
    with pytest.raises(ValueError, match='at least one type'):
        StopRule.of_type()
    with pytest.raises(TypeError, match='classes/types only'):
        StopRule.of_type(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='at least one key'):
        StopRule.at_key()
    with pytest.raises(TypeError, match='hashable keys'):
        StopRule.at_key([])
    with pytest.raises(TypeError, match='not bool'):
        StopRule.from_depth(True)
    with pytest.raises(TypeError, match='int'):
        StopRule.from_depth(1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='non-negative'):
        StopRule.from_depth(-1)
    with pytest.raises(ValueError, match='at least one key'):
        StopRule.has_keys()
    with pytest.raises(TypeError, match='hashable keys'):
        StopRule.has_keys({})
    with pytest.raises(TypeError, match='hashable keys'):
        StopRule.diff_key([])


def test_predicate_rule_base_call_raises():
    # Arrange
    class IncompleteRule(StopRule):
        pass

    rule = IncompleteRule()

    # Act / Assert
    with pytest.raises(NotImplementedError):
        rule({}, {}, PathContext())
