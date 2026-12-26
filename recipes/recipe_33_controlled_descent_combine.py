"""
Recipe 33: Controlled Descent with combine()

This recipe demonstrates how to combine JSON-like payloads while treating
specific structures as indivisible atoms using `StopRule.MAPPINGS_ONLY`,
`StopRule.has_keys()`, and `StopRule.diff_key()`.
"""

from mappingtools.operators import combine
from mappingtools.resolvers import DecisionMetric, Resolver
from mappingtools.traversal import StopRule


def main() -> None:
    """Merge API payloads without corrupting lists, value objects, or variants."""
    base = {
        'id': 1,
        'tags': ['admin', 'ops'],
        'price': {'amount': 100, 'currency': 'USD'},
        'shape': {'type': 'circle', 'r': 5},
        'meta': {'region': 'us-east', 'owner': 'platform'},
    }
    patch = {
        'tags': ['viewer'],
        'price': {'amount': 90, 'currency': 'EUR'},
        'shape': {'type': 'rect', 'w': 3, 'h': 4},
        'meta': {'region': 'eu-west'},
    }

    rule = StopRule.MAPPINGS_ONLY | StopRule.has_keys('amount', 'currency') | StopRule.diff_key('type')

    merged, metrics = combine(
        base,
        patch,
        op=Resolver.LAST,
        decision_metrics=[DecisionMetric.CONFLICT_COUNT, DecisionMetric.PROVENANCE],
        stop_when=rule,
    )

    assert merged == {
        'id': 1,
        'tags': ['viewer'],
        'price': {'amount': 90, 'currency': 'EUR'},
        'shape': {'type': 'rect', 'w': 3, 'h': 4},
        'meta': {'region': 'eu-west', 'owner': 'platform'},
    }
    assert metrics['CONFLICT_COUNT'] == {
        'id': 0,
        'tags': 1,
        'price': 1,
        'shape': 1,
        'meta': {'region': 1, 'owner': 0},
    }
    assert metrics['PROVENANCE'] == {
        'id': 0,
        'tags': 1,
        'price': 1,
        'shape': 1,
        'meta': {'region': 1, 'owner': 0},
    }

    print('Merged:', merged)
    print('Conflicts:', metrics['CONFLICT_COUNT'])


def test_main() -> None:
    """Verify Recipe 33 executes cleanly under pytest."""
    main()


if __name__ == '__main__':
    main()
