"""
Recipe 34: Structural Equivalence & Fingerprinting

This recipe demonstrates how to configure `Equivalence` specifications for
content-addressed cache keys, custom domain projection (`Decimal`), and
equivalence-aware `combine()` conflict resolution and decision metrics.
"""

from decimal import Decimal

from mappingtools.equivalence import Equivalence, SequenceMode
from mappingtools.operators import combine
from mappingtools.resolvers import AtomUnion, DecisionMetric, Resolver
from mappingtools.traversal import StopRule


def _project_decimal(value: object) -> object:
    return {'decimal': str(value.normalize())} if isinstance(value, Decimal) else value


def main() -> None:
    """Compare, fingerprint, and combine API payloads under structural equivalence."""
    payload_a = {
        'request_id': 'req-1',
        'price': Decimal('10.00'),
        'count': 1,
        'note': None,
        'tags': ['Admin', 'ops', 'admin'],
    }
    payload_b = {
        'request_id': 'req-2',
        'price': Decimal('10'),
        'count': 1.0,
        'tags': ['OPS', 'admin'],
    }

    cache_eq = Equivalence.JSON.replace(
        sequence_mode=SequenceMode.SET,
        case_sensitive=False,
        ignore_keys=['request_id'],
        ignore_none_values=True,
        normalizer=_project_decimal,
    )

    assert cache_eq.equal(payload_a, payload_b)
    assert cache_eq.canonicalize(payload_a) == cache_eq.canonicalize(payload_b)
    assert cache_eq.fingerprint_hex(payload_a) == cache_eq.fingerprint_hex(payload_b)

    tag_eq = Equivalence(sequence_mode=SequenceMode.SET, case_sensitive=False)
    merged, metrics = combine(
        {'tags': ['admin', 'ops'], 'env': 'prod'},
        {'tags': ['OPS', 'admin'], 'env': 'staging'},
        stop_when=StopRule.at_key('tags'),
        op=Resolver.LAST,
        decision_metrics=[
            DecisionMetric.AUDIT.with_equivalence(tag_eq),
            DecisionMetric.CONFLICT_COUNT.with_equivalence(tag_eq),
            DecisionMetric.PROVENANCE.with_equivalence(tag_eq),
        ],
    )
    assert metrics['AUDIT']['tags'] == 'clean'
    assert metrics['CONFLICT_COUNT'] == {'tags': 0, 'env': 1}
    assert metrics['PROVENANCE'] == {'tags': 1, 'env': 1}

    strict_tags = combine(
        {'tags': ['admin', 'ops']},
        {'tags': ['OPS', 'admin']},
        stop_when=StopRule.at_key('tags'),
        op=Resolver.strict(tag_eq, keep='first'),
    )
    assert strict_tags == {'tags': ['admin', 'ops']}

    unioned = combine(
        {'tags': ['admin', 'ops']},
        {'tags': ['viewer']},
        stop_when=StopRule.at_key('tags'),
        op=Resolver.union(tag_eq),
    )
    assert unioned == {'tags': AtomUnion([['admin', 'ops'], ['viewer']], eq=tag_eq)}

    print('Cache key:', cache_eq.fingerprint_hex(payload_a))
    print('Merged:', merged)
    print('Unioned:', unioned)


def test_main() -> None:
    """Verify Recipe 34 executes cleanly under pytest."""
    main()


if __name__ == '__main__':
    main()
