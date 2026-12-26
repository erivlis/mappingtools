"""CodSpeed benchmarks for `mappingtools.equivalence` and resolver/metric integrations."""

import pytest

from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import DecisionMetric, Resolver
from mappingtools.traversal import StopRule


@pytest.mark.parametrize(
    ('label', 'eq'),
    [
        ('strict', Equivalence.STRICT),
        ('json', Equivalence.JSON),
        (
            'filtered',
            Equivalence.JSON.replace(ignore_keys=['tags'], ignore_none_values=True),
        ),
    ],
    ids=lambda item: item if isinstance(item, str) else '',
)
def test_equivalence_equal(benchmark, nested_tree, label, eq):
    result = benchmark(eq.equal, nested_tree, nested_tree)
    assert result is True


@pytest.mark.parametrize(
    ('label', 'eq'),
    [
        ('strict', Equivalence.STRICT),
        ('json', Equivalence.JSON),
    ],
    ids=lambda item: item if isinstance(item, str) else '',
)
def test_equivalence_canonicalize(benchmark, nested_tree, label, eq):
    result = benchmark(eq.canonicalize, nested_tree)
    assert result


@pytest.mark.parametrize(
    ('label', 'eq'),
    [
        ('strict', Equivalence.STRICT),
        ('json', Equivalence.JSON),
        (
            'filtered',
            Equivalence.JSON.replace(ignore_keys=['tags'], ignore_none_values=True),
        ),
    ],
    ids=lambda item: item if isinstance(item, str) else '',
)
def test_equivalence_fingerprint(benchmark, nested_tree, label, eq):
    result = benchmark(eq.fingerprint, nested_tree)
    assert len(result) == 32


def test_equivalence_equal_wide_mapping(benchmark, wide_tree):
    result = benchmark(Equivalence.JSON.equal, wide_tree, wide_tree)
    assert result is True


def test_combine_with_equivalence_strict_and_metric(benchmark, tree_pair):
    tree1, tree2 = tree_pair
    tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    metric = DecisionMetric.CONFLICT_COUNT.with_equivalence(tag_eq)
    result, metrics = benchmark(
        combine,
        tree1,
        tree2,
        Resolver.LAST,
        [metric],
        stop_when=StopRule.at_key('tags'),
    )
    assert result
    assert metrics


def test_combine_with_equivalence_union(benchmark, tree_pair):
    tree1, tree2 = tree_pair
    tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    result = benchmark(
        combine,
        tree1,
        tree2,
        Resolver.union(tag_eq),
        stop_when=StopRule.at_key('tags'),
    )
    assert result
